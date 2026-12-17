import { accessSync, constants, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const root =
  process.env.QMD_RUNTIME || fileURLToPath(new URL("..", import.meta.url));
const require = createRequire(root + "/package.json");
const model = process.env.JARVIS_EMBED;
const database = process.env.JARVIS_DB;
const dimensions = 1024;
const current = "v.id = d.id AND v.fingerprint = d.fingerprint";
// Queue and status scans only need IDs and versions. Keep 4 KiB blobs off this path.
const versions = `docs d LEFT JOIN qmd_vectors v INDEXED BY qmd_vectors_current ON ${current}`;

function status(db, initialized) {
  const { total, indexed } = db
    .prepare(
      initialized
        ? `SELECT count(*) total, count(v.id) AS "indexed" FROM ${versions}`
        : 'SELECT count(*) total, 0 AS "indexed" FROM docs',
    )
    .get();
  return { indexed, total, pending: total - indexed };
}

function vector(row) {
  if (
    row?.embedding?.length !== dimensions ||
    !row.embedding.every(Number.isFinite)
  ) {
    throw new Error("Missing or invalid Qwen3 embedding");
  }
  const data = Float32Array.from(row.embedding);
  if (!data.every(Number.isFinite) || !data.some((x) => x !== 0)) {
    throw new Error("Invalid float32 embedding");
  }
  return data;
}

async function withModel(run) {
  // Set these before importing the native binding, including for direct CLI use.
  process.env.GGML_METAL_NO_RESIDENCY = "1";
  process.env.QMD_EMBED_PARALLELISM = "2";
  accessSync(model, constants.R_OK);
  const qmd = await import(
    pathToFileURL(root + "/node_modules/@tobilu/qmd/dist/llm.js")
  );
  const llm = new qmd.LlamaCpp({ embedModel: model });
  try {
    return await run(llm, qmd);
  } finally {
    await llm.dispose();
  }
}

async function embed(db, limit) {
  db.exec(`
    CREATE TABLE IF NOT EXISTS qmd_vectors (
      id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL,
      embedding BLOB NOT NULL CHECK(length(embedding) = ${dimensions * 4})
    );
    CREATE INDEX IF NOT EXISTS qmd_vectors_current ON qmd_vectors(id, fingerprint);
    CREATE TRIGGER IF NOT EXISTS qmd_doc_deleted AFTER DELETE ON docs
      BEGIN DELETE FROM qmd_vectors WHERE id = OLD.id; END;
    CREATE TRIGGER IF NOT EXISTS qmd_doc_changed AFTER UPDATE OF fingerprint ON docs
      WHEN NEW.fingerprint IS NOT OLD.fingerprint
      BEGIN DELETE FROM qmd_vectors WHERE id = OLD.id; END;
  `);
  const pending = db.prepare(`
    SELECT d.id, d.fingerprint, d.body FROM ${versions} WHERE v.id IS NULL
    ORDER BY d.priority DESC, d.id ASC LIMIT ?`);
  // Recheck each version under the write lock in case sync ran during inference.
  const save = db.prepare(`
    INSERT INTO qmd_vectors(id, fingerprint, embedding)
    SELECT id, fingerprint, ? FROM docs WHERE id = ? AND fingerprint = ?
    ON CONFLICT(id) DO UPDATE SET fingerprint = excluded.fingerprint, embedding = excluded.embedding
    WHERE qmd_vectors.fingerprint IS NOT excluded.fingerprint`);
  const commit = db.transaction((docs, vectors) =>
    docs.reduce(
      (n, d, i) => n + save.run(vectors[i], d.id, d.fingerprint).changes,
      0,
    ),
  );

  let processed = 0,
    saved = 0;
  const next = () => pending.all(Math.min(16, limit - processed));
  let docs = next();
  if (docs.length) {
    await withModel(async (llm, qmd) => {
      while (docs.length) {
        const texts = docs.map((d) =>
          qmd.formatDocForEmbedding(d.body, undefined, model),
        );
        const rows = await llm.embedBatch(texts);
        if (rows?.length !== docs.length)
          throw new Error("Incomplete embedding batch");
        saved += commit.immediate(docs, rows.map(vector));
        processed += docs.length;
        if (processed >= limit) break;
        docs = next();
      }
    });
  }
  return { processed, saved, ...status(db, true) };
}

async function search(db, limit, initialized) {
  const query = readFileSync(0, "utf8").trim();
  if (!query) throw new Error("Expected a non-empty query on stdin");
  if (!initialized || !db.prepare("SELECT 1 FROM qmd_vectors LIMIT 1").get())
    return [];
  require("sqlite-vec").load(db);
  const needle = await withModel(async (llm, qmd) =>
    vector(await llm.embed(qmd.formatQueryForEmbedding(query, model))),
  );
  const scope = JSON.parse(process.env.JARVIS_WECHAT_FILTER || "{}");
  const filters = [],
    args = [];
  for (const [key, clause] of [
    ["chat", "d.chat = ?"],
    ["since", "d.day >= ?"],
    ["until", "d.day < ?"],
  ]) {
    if (scope[key]) {
      filters.push(clause);
      args.push(scope[key]);
    }
  }
  const where = filters.length ? "WHERE " + filters.join(" AND ") : "";
  return db
    .prepare(
      `
    SELECT v.id, vec_distance_cosine(v.embedding, ?) distance
    FROM qmd_vectors v JOIN docs d ON ${current}
    ${where} ORDER BY distance, v.id LIMIT ?`,
    )
    .all(needle, ...args, limit);
}

async function main() {
  const [command, arg, ...extra] = process.argv.slice(2);
  const limit = Number(arg);
  if (
    extra.length ||
    (command === "status"
      ? arg !== undefined
      : !["embed", "search"].includes(command) ||
        !Number.isSafeInteger(limit) ||
        limit < 1)
  ) {
    throw new Error("Usage: node vector.mjs status | embed N | search K");
  }
  const Database = require("better-sqlite3");
  const db = new Database(database, {
    readonly: command !== "embed",
    fileMustExist: true,
    timeout: 30_000,
  });
  try {
    if (command === "embed") return await embed(db, limit);
    const initialized = !!db
      .prepare(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='qmd_vectors'",
      )
      .get();
    if (command === "status") return status(db, initialized);
    return await search(db, limit, initialized);
  } finally {
    db.close();
  }
}

try {
  process.stdout.write(JSON.stringify(await main()) + "\n");
} catch (error) {
  console.error("vector:", error.message);
  process.exitCode = 1;
}
