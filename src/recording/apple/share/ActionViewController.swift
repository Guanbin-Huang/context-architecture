import UIKit
import UniformTypeIdentifiers
import Security

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

private struct Receipt: Decodable {
    let ok: Bool
    let text: String?
}

private func readToken() -> String? {
    guard let group = Bundle.main.object(forInfoDictionaryKey: "JarvisKeychainGroup") as? String else {
        return nil
    }
    let query: [CFString: Any] = [
        kSecClass: kSecClassGenericPassword,
        kSecAttrAccessGroup: group,
        kSecAttrService: "jarvis.share",
        kSecAttrAccount: "main",
        kSecReturnData: true,
        kSecMatchLimit: kSecMatchLimitOne
    ]
    var result: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
          let data = result as? Data,
          let value = String(data: data, encoding: .utf8), !value.isEmpty else { return nil }
    return value
}

final class ActionViewController: UIViewController {
    private let titleLabel = UILabel()
    private let summary = UITextView()
    private let spinner = UIActivityIndicatorView(style: .large)
    private let symbol = UIImageView()
    private let button = UIButton(configuration: .filled())
    private var loading: Progress?
    private var sending: Task<Void, Never>?
    private var closed = false
    private var succeeded = false

    override func viewDidLoad() {
        super.viewDidLoad()
        preferredContentSize = CGSize(width: 400, height: 390)
        view.backgroundColor = .systemGroupedBackground
        titleLabel.font = .preferredFont(forTextStyle: .title2)
        titleLabel.adjustsFontForContentSizeCategory = true
        titleLabel.textAlignment = .center
        titleLabel.numberOfLines = 0
        titleLabel.text = "正在读取截图"
        summary.font = .preferredFont(forTextStyle: .body)
        summary.adjustsFontForContentSizeCategory = true
        summary.backgroundColor = .secondarySystemGroupedBackground
        summary.layer.cornerRadius = 16
        summary.textContainerInset = .init(top: 16, left: 12, bottom: 16, right: 12)
        summary.isEditable = false
        summary.isHidden = true
        symbol.contentMode = .scaleAspectFit
        symbol.preferredSymbolConfiguration = .init(pointSize: 38, weight: .medium)
        symbol.isHidden = true
        button.configuration?.title = "取消"
        button.configuration?.cornerStyle = .large
        button.addTarget(self, action: #selector(close), for: .touchUpInside)
        spinner.startAnimating()
        let content = UIStackView(arrangedSubviews: [spinner, symbol, titleLabel, summary, button])
        content.axis = .vertical
        content.spacing = 16
        content.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(content)
        let safe = view.safeAreaLayoutGuide
        let height = summary.heightAnchor.constraint(equalToConstant: 164)
        height.priority = .defaultHigh
        NSLayoutConstraint.activate([
            content.leadingAnchor.constraint(equalTo: safe.leadingAnchor, constant: 24),
            content.trailingAnchor.constraint(equalTo: safe.trailingAnchor, constant: -24),
            content.centerYAnchor.constraint(equalTo: safe.centerYAnchor),
            content.topAnchor.constraint(greaterThanOrEqualTo: safe.topAnchor, constant: 12),
            button.heightAnchor.constraint(greaterThanOrEqualToConstant: 50),
            height
        ])
        start()
    }

    private func start() {
        let files = extensionContext?.inputItems.compactMap { $0 as? NSExtensionItem }
            .flatMap { $0.attachments ?? [] } ?? []
        let type = UTType.image.identifier
        guard files.count == 1, let file = files.first, file.hasItemConformingToTypeIdentifier(type) else {
            show("请一次选择一张图片")
            return
        }
        loading = file.loadFileRepresentation(forTypeIdentifier: type) { [weak self] url, _ in
            // The provider removes the temporary file when this callback returns.
            let jpeg = url.flatMap { Screenshot.jpeg(at: $0) }
            let token = readToken()
            Task { @MainActor [weak self] in
                guard let self, !closed else { return }
                guard let jpeg else { show("图片读取失败，请重新分享"); return }
                guard let token else { show("请先打开一次贾维斯，再分享截图"); return }
                titleLabel.text = "正在发给贾维斯"
                sending = Task { [weak self] in
                    await self?.upload(jpeg, token: token)
                }
            }
        }
    }

    private func upload(_ jpeg: Data, token: String) async {
        let url = URL(string: "https://jarvis.example.invalid/api/jarvis-reminders/screenshot")!
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("image/jpeg", forHTTPHeaderField: "Content-Type")
        request.setValue("1", forHTTPHeaderField: "X-Jarvis")
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 50
        configuration.timeoutIntervalForResource = 65
        configuration.urlCache = nil
        configuration.httpShouldSetCookies = false
        let session = URLSession(configuration: configuration, delegate: NoRedirect(), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        do {
            let (data, result) = try await session.upload(for: request, from: jpeg)
            guard !closed else { return }
            let status = (result as? HTTPURLResponse)?.statusCode
            guard status == 200, let receipt = try? JSONDecoder().decode(Receipt.self, from: data),
                  receipt.ok else {
                if status == 401 || status == 403 {
                    show("请重新打开贾维斯，再分享截图")
                } else {
                    show("发送失败，请稍后重试")
                }
                return
            }
            let text = receipt.text?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            show("已发给贾维斯", preview: text)
        } catch {
            if !closed { show("未收到确认，请到贾维斯查看") }
        }
    }

    private func show(_ title: String, preview: String? = nil) {
        succeeded = preview != nil
        spinner.stopAnimating()
        spinner.isHidden = true
        symbol.image = UIImage(systemName: succeeded ? "checkmark.circle.fill" : "exclamationmark.circle")
        symbol.tintColor = succeeded ? .systemGreen : .systemOrange
        symbol.isHidden = false
        titleLabel.text = title
        if let preview {
            summary.text = preview.isEmpty ? "可在贾维斯内查看" : preview + "\n\n可在贾维斯内查看"
            summary.isHidden = false
            summary.setContentOffset(.zero, animated: false)
        }
        button.configuration?.title = succeeded ? "完成" : "关闭"
        UIAccessibility.post(notification: .screenChanged, argument: titleLabel)
    }

    @objc private func close() {
        guard !closed else { return }
        closed = true
        loading?.cancel()
        sending?.cancel()
        if succeeded {
            extensionContext?.completeRequest(returningItems: nil)
        } else {
            extensionContext?.cancelRequest(withError: CocoaError(.userCancelled))
        }
    }
}
