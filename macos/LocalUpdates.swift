import AppKit

// Source builds only. Check the published version, never a development branch.
// The only action is opening the guide on the project's own site.
@MainActor
final class LocalUpdates: NSObject {
    struct Release: Decodable {
        let tag_name: String
        let draft: Bool
        let prerelease: Bool

        func newer(than current: String) throws -> String? {
            guard !draft, !prerelease,
                  tag_name.range(of: #"\Av[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}\z"#,
                                 options: .regularExpression) != nil else {
                throw URLError(.cannotParseResponse)
            }
            let version = String(tag_name.dropFirst())
            return version.compare(current, options: .numeric) == .orderedDescending ? version : nil
        }
    }

    private static let repository = URL(string: "https://github.com/bricehoehn/persistence-harness")!
    static let endpoint = URL(string: "https://api.github.com/repos\(repository.path)/releases/latest")!
    private let current: String
    private let defaults: UserDefaults
    private let enabled = "CheckPublishedVersions"
    private let last = "LastReleaseCheck"
    private var timer: Timer?
    private var checking = false
    private var manual = false

    init(version: String, menu: NSMenu, defaults: UserDefaults = .standard) {
        self.current = version
        self.defaults = defaults
        super.init()
        defaults.register(defaults: [enabled: true])
        menu.addItem(withTitle: "Check for Updates…", action: #selector(checkNow), keyEquivalent: "").target = self
        let item = menu.addItem(withTitle: "Automatically Check for Updates", action: #selector(toggle(_:)), keyEquivalent: "")
        item.target = self
        item.state = defaults.bool(forKey: enabled) ? .on : .off
    }

    @objc private func toggle(_ item: NSMenuItem) {
        let on = !defaults.bool(forKey: enabled)
        defaults.set(on, forKey: enabled)
        item.state = on ? .on : .off
        if on { scheduled() }
    }

    func start() {
        guard timer == nil else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 3600, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.scheduled() }
        }
        scheduled()
    }

    private func scheduled() {
        guard defaults.bool(forKey: enabled) else { return }
        if let date = defaults.object(forKey: last) as? Date,
           (0..<86400).contains(-date.timeIntervalSinceNow) { return }
        check()
    }

    @objc private func checkNow() {
        manual = true
        check()
    }

    private func check() {
        guard !checking else { return }
        checking = true
        Task {
            defer { checking = false; manual = false }
            let session = URLSession(configuration: .ephemeral)
            defer { session.finishTasksAndInvalidate() }
            do {
                let request = URLRequest(url: Self.endpoint, cachePolicy: .reloadIgnoringLocalCacheData,
                                         timeoutInterval: 20)
                let (data, response) = try await session.data(for: request)
                guard (response as? HTTPURLResponse)?.statusCode == 200 else {
                    throw URLError(.badServerResponse)
                }
                let release = try JSONDecoder().decode(Release.self, from: data)
                let next = try release.newer(than: current)
                defaults.set(Date(), forKey: last)
                if let next, manual || defaults.bool(forKey: enabled) {
                    let alert = NSAlert()
                    alert.messageText = "Persistence Harness \(next) is available"
                    alert.informativeText = "You have \(current). This Mac build updates manually. Opening the guide leaves your runs alone."
                    alert.addButton(withTitle: "Open Mac Update Guide")
                    alert.addButton(withTitle: "Later")
                    if alert.runModal() == .alertFirstButtonReturn {
                        NSWorkspace.shared.open(Self.repository.appendingPathComponent("blob/v\(next)/MACOS.md"))
                    }
                } else if manual {
                    notice("You have \(current). No newer release is available.")
                }
            } catch {
                if manual { notice("Couldn’t check GitHub for updates. Try again later.") }
            }
        }
    }

    private func notice(_ words: String) {
        let alert = NSAlert()
        alert.messageText = words
        alert.runModal()
    }
}
