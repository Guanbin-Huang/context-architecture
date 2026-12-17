"""Run with the server virtual environment after building the web app. No login or audio required."""

import asyncio, os, re, sys, tempfile, json
from pathlib import Path


async def check(root):
    server_dir = root / "server"
    sys.path.insert(0, str(server_dir))
    from alldayrec import server, audio, routes_pages, quick_ask, jarvis_actions, voice_learning

    assert Path(server.__file__).resolve().is_relative_to(server_dir.resolve())
    assert quick_ask.context_seconds("说明一下") == 120
    assert quick_ask.context_seconds("看看前后五分钟") == 300
    assert jarvis_actions.kind("帮我发微信") == "wechat_denied"
    assert audio.retired("AppleWatch")
    os.environ["JARVIS_WATCH"] = "1"
    assert not audio.retired("AppleWatch")
    try:
        await quick_ask.gpt({})
    except RuntimeError as e:
        assert "disabled" in str(e)
    else:
        raise AssertionError("AI guard")
    page = await routes_pages.page()
    html = Path(page.path).read_text()
    assert "/jarvis/" not in html
    names = set(re.findall(r'(?:src|href)="/assets/([^"]+)"', html))
    assert len([n for n in names if n.startswith("jv-")]) == 9
    for name in names:
        asset = await routes_pages.asset(name)
        assert Path(asset.path).stat().st_size > 0
    print("Web assets verified:", len(names), "| wake window, action and watch checks passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        os.environ.update(
            DATA_DIR=d, ENGINE="local", DRAFT_ENGINE="local", JARVIS_WATCH="0", JARVIS_ALLOW_AI="0"
        )
        asyncio.run(check(Path(sys.argv[1]).resolve()))
