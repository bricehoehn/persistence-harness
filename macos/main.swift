import AppKit
import WebKit
#if canImport(Sparkle)
import Sparkle
#endif

private let appName = "Persistence Harness"
@MainActor
final class Desktop: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    private var window: NSWindow!
    private var localUpdates: LocalUpdates?
    #if canImport(Sparkle)
    private var updater: SPUStandardUpdaterController?
    #endif
    private var setup: Onboarding?
    private var web: WKWebView!
    private var spinner = NSProgressIndicator()
    private var loading = false
    private var reporting = false
    private var observation: NSKeyValueObservation?
    private var downloads = [ObjectIdentifier: WKDownload]()
    private var targets = [ObjectIdentifier: (URL, URL)]()

    func applicationDidFinishLaunching(_ notification: Notification) {
        setMenus()
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1160, height: 780),
                          styleMask: [.titled,.closable,.miniaturizable,.resizable],
                          backing: .buffered, defer: false)
        window.title = appName
        window.minSize = .init(width: 600, height: 460)
        window.isReleasedWhenClosed = false
        window.isRestorable = false
        window.delegate = self
        window.center()
        window.setFrameAutosaveName("HarnessMain")
        let config = WKWebViewConfiguration()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        web = WKWebView(frame: window.contentView!.bounds, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = false
        web.allowsLinkPreview = false
        web.autoresizingMask = [.width, .height]
        window.contentView!.addSubview(web)
        spinner.style = .spinning
        spinner.isDisplayedWhenStopped = false
        spinner.translatesAutoresizingMaskIntoConstraints = false
        window.contentView!.addSubview(spinner)
        NSLayoutConstraint.activate([spinner.centerXAnchor.constraint(equalTo: web.centerXAnchor),
                                     spinner.centerYAnchor.constraint(equalTo: web.centerYAnchor)])
        observation = web.observe(\.title, options: [.new]) { [weak self] _, _ in
            DispatchQueue.main.async {
                guard let self else { return }
                let title = self.web.title ?? ""
                self.window.title = title.isEmpty || title.contains("127.0.0.1") || title.contains("?t=")
                    ? appName : appName + " — " + title
            }
        }
        showWindow()
        begin()
    }

    private func begin() {
        if bundled != nil && ["env", "source/place.txt"].contains(where: {
            FileManager.default.fileExists(atPath: support.appendingPathComponent($0).path)
        }) {
            let alert = NSAlert()
            alert.messageText = "Development installation found"
            alert.informativeText = "Keep using the original app with this installation. Its runs and settings have been left untouched."
            alert.runModal()
            NSApp.terminate(nil)
            return
        }
        let registry = support.appendingPathComponent("storage/registry/run-selection.db")
        if bundled == nil || FileManager.default.fileExists(atPath: registry.path) {
            reconnect()
            return
        }
        let form = setup ?? Onboarding()
        setup = form
        guard let config = form.run() else { NSApp.terminate(nil); return }
        loading = true
        spinner.startAnimation(nil)
        window.title = "Setting up Persistence Harness · Downloading and verifying files…"
        DispatchQueue.global(qos: .userInitiated).async { [self] in
            let (ok, message) = helper("setup", payload: config)
            DispatchQueue.main.async { [self] in
                self.loading = false
                self.spinner.stopAnimation(nil)
                if ok { self.setup = nil; self.reconnect(); return }
                let alert = NSAlert()
                alert.messageText = "Setup could not finish"
                alert.informativeText = message.isEmpty ? "See the desktop log in Application Support." : message
                alert.addButton(withTitle: "Review settings")
                alert.addButton(withTitle: "Quit")
                if alert.runModal() == .alertFirstButtonReturn { self.begin() }
                else { NSApp.terminate(nil) }
            }
        }
    }

    #if canImport(Sparkle)
    @objc private func toggleUpdateChecks(_ sender: NSMenuItem) {
        guard let service = updater?.updater else { return }
        service.automaticallyChecksForUpdates.toggle()
        sender.state = service.automaticallyChecksForUpdates ? .on : .off
    }
    #endif

    private func setMenus() {
        let bar = NSMenu()
        func menu(_ title: String) -> NSMenu {
            let item = bar.addItem(withTitle: title, action: nil, keyEquivalent: "")
            let m = NSMenu(title: title)
            item.submenu = m
            return m
        }
        let app = menu(appName)
        app.addItem(withTitle: "About " + appName, action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        if !preview && Bundle.main.object(forInfoDictionaryKey: "HarnessSourceBuild") as? Bool == true,
           let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String {
            localUpdates = LocalUpdates(version: version, menu: app)
        }
        #if canImport(Sparkle)
        if !preview && Bundle.main.object(forInfoDictionaryKey: "SUPublicEDKey") != nil {
            let controller = SPUStandardUpdaterController(startingUpdater: true, updaterDelegate: nil, userDriverDelegate: nil)
            updater = controller
            app.addItem(withTitle: "Check for Updates…", action: #selector(SPUStandardUpdaterController.checkForUpdates(_:)), keyEquivalent: "").target = controller
            let checks = app.addItem(withTitle: "Automatically Check for Updates", action: #selector(toggleUpdateChecks(_:)), keyEquivalent: "")
            checks.target = self
            checks.state = controller.updater.automaticallyChecksForUpdates ? .on : .off
        }
        #endif
        app.addItem(.separator())
        app.addItem(withTitle: "Hide " + appName, action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Quit " + appName, action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let file = menu("File")
        file.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        let edit = menu("Edit")
        for (title, action, key) in [("Undo","undo:","z"),("Redo","redo:","Z"),("Cut","cut:","x"),
                                      ("Copy","copy:","c"),("Paste","paste:","v"),("Select All","selectAll:","a")] {
            edit.addItem(withTitle: title, action: NSSelectorFromString(action), keyEquivalent: key)
        }
        let view = menu("View")
        view.addItem(withTitle: "Reconnect to Harness", action: #selector(reconnect), keyEquivalent: "r").target = self
        view.addItem(.separator())
        for (title, key, tag) in [("Zoom In","=",1),("Zoom Out","-",-1),("Actual Size","0",0)] {
            let item = view.addItem(withTitle: title, action: #selector(zoom(_:)), keyEquivalent: key)
            item.tag = tag
            item.target = self
        }
        view.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f").keyEquivalentModifierMask = [.command,.control]
        let win = menu("Window")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        win.addItem(withTitle: "Show Harness", action: #selector(showWindow), keyEquivalent: "1").target = self
        NSApp.windowsMenu = win
        NSApp.mainMenu = bar
    }

    @objc private func zoom(_ item: NSMenuItem) {
        web.pageZoom = item.tag == 0 ? 1 : max(0.6, min(2.2, web.pageZoom + CGFloat(item.tag) * 0.1))
    }

    @objc private func showWindow() {
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showWindow()
        return true
    }

    @objc private func reconnect() {
        guard !loading && !reporting else { return }
        loading = true
        spinner.startAnimation(nil)
        DispatchQueue.global(qos: .userInitiated).async { [self] in
            let address = connectToHost()
            DispatchQueue.main.async { [self] in
                guard let address else { self.failure(); return }
                self.web.load(URLRequest(url: address, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20))
            }
        }
    }

    private func failure() {
        loading = false
        spinner.stopAnimation(nil)
        guard !reporting else { return }
        reporting = true
        let alert = NSAlert()
        alert.messageText = "Can’t reach the local harness"
        alert.informativeText = "Reconnect to the control window. Reconnecting leaves any active run alone."
        alert.addButton(withTitle: "Reconnect")
        alert.addButton(withTitle: "Show Logs")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { [weak self] result in
            self?.reporting = false
            if result == .alertFirstButtonReturn { self?.reconnect() }
            if result == .alertSecondButtonReturn { NSWorkspace.shared.open(support.appendingPathComponent("logs")) }
        }
    }

    func webView(_ view: WKWebView, didFinish navigation: WKNavigation!) {
        loading = false
        spinner.stopAnimation(nil)
        window.makeFirstResponder(view)
        localUpdates?.start()
    }
    func webView(_ view: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { failure() }
    }
    func webView(_ view: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { failure() }
    }
    func webViewWebContentProcessDidTerminate(_ view: WKWebView) { failure() }

    private func local(_ url: URL?) -> Bool {
        guard let url else { return false }
        return url.scheme == "http" && url.host == "127.0.0.1" && url.port == localPort
            && url.user == nil && url.password == nil
    }

    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        if action.shouldPerformDownload && (local(url) || url?.absoluteString.hasPrefix("blob:http://127.0.0.1:\(localPort)/") == true) {
            decisionHandler(.download)
        } else if local(url) && action.targetFrame?.isMainFrame == true {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
            if action.navigationType == .linkActivated, let url, url.scheme == "https", let host = url.host {
                let alert = NSAlert()
                alert.messageText = "Open \(host) in your browser?"
                alert.addButton(withTitle: "Open")
                alert.addButton(withTitle: "Cancel")
                alert.beginSheetModal(for: window) { result in
                    if result == .alertFirstButtonReturn { NSWorkspace.shared.open(url) }
                }
            }
        }
    }
    func webView(_ view: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if response.response.url?.scheme == "blob" { decisionHandler(.download); return }
        guard local(response.response.url) else { decisionHandler(.cancel); return }
        if let status = (response.response as? HTTPURLResponse)?.statusCode, status >= 400 {
            decisionHandler(.cancel)
            failure()
            return
        }
        decisionHandler(response.canShowMIMEType ? .allow : .download)
    }

    func webView(_ view: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard frame.isMainFrame && local(frame.request.url) else { completionHandler(nil); return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.urls : nil) }
    }
    func webView(_ view: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = appName
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }
    func webView(_ view: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = appName
        alert.informativeText = message
        alert.addButton(withTitle: "Continue")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { result in completionHandler(result == .alertFirstButtonReturn) }
    }
    func webView(_ view: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        alert.window.initialFirstResponder = field
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { result in completionHandler(result == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    func webView(_ view: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        downloads[ObjectIdentifier(download)] = download
        download.delegate = self
    }
    func webView(_ view: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        downloads[ObjectIdentifier(download)] = download
        download.delegate = self
    }
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let key = ObjectIdentifier(download)
        let panel = NSSavePanel()
        panel.nameFieldStringValue = (suggestedFilename as NSString).lastPathComponent
        panel.beginSheetModal(for: window) { [weak self] result in
            guard result == .OK, let target = panel.url, let self else {
                self?.downloads[key] = nil
                completionHandler(nil)
                return
            }
            let temp = target.deletingLastPathComponent().appendingPathComponent(".harness-" + UUID().uuidString)
            self.targets[key] = (temp, target)
            completionHandler(temp)
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        let key = ObjectIdentifier(download)
        downloads[key] = nil
        guard let (temp, target) = targets.removeValue(forKey: key) else { return }
        do {
            if FileManager.default.fileExists(atPath: target.path) {
                _ = try FileManager.default.replaceItemAt(target, withItemAt: temp)
            } else {
                try FileManager.default.moveItem(at: temp, to: target)
            }
        } catch {
            try? FileManager.default.removeItem(at: temp)
            saveFailure()
        }
    }
    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let key = ObjectIdentifier(download)
        downloads[key] = nil
        guard let (temp, _) = targets.removeValue(forKey: key) else { return }
        try? FileManager.default.removeItem(at: temp)
        saveFailure()
    }
    private func saveFailure() {
        let alert = NSAlert()
        alert.messageText = "Couldn’t save the file"
        alert.informativeText = "Check the destination and available space, then try saving again."
        alert.beginSheetModal(for: window)
    }
}

@main
struct HarnessApp {
    @MainActor static func main() {
        let app = NSApplication.shared
        let desktop = Desktop()
        app.setActivationPolicy(.regular)
        app.delegate = desktop
        withExtendedLifetime(desktop) { app.run() }
    }
}
