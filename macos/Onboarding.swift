import AppKit
import Foundation

// The window-only developer build keeps its original location.
let bundled = Bundle.main.url(forResource: "Payload", withExtension: nil)
let preview = Bundle.main.object(forInfoDictionaryKey: "HarnessPreview") as? Bool == true
let localPort = preview ? 8772 : 8771
let support = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/Application Support", isDirectory: true)
    .appendingPathComponent(preview ? "Harness Preview" : "Persistence Harness", isDirectory: true)

func helper(_ action: String, payload: Data? = nil) -> (Bool, String) {
    let task = Process(), output = Pipe()
    if bundled == nil && Bundle.main.object(forInfoDictionaryKey: "HarnessPreview") != nil {
        return (false, "The app is missing its runtime. Replace it with a complete copy.")
    }
    if let bundle = bundled {
        task.executableURL = bundle.appendingPathComponent("python/bin/python3.13")
        task.currentDirectoryURL = bundle
        task.arguments = ["-I", "-B", "bootstrap.py", action]
    } else {
        task.executableURL = support.appendingPathComponent("env/bin/python")
        task.currentDirectoryURL = support.appendingPathComponent("source")
        task.arguments = ["mac_window.py", action]
    }
    task.standardOutput = output
    task.standardError = FileHandle.nullDevice
    let input = Pipe()
    task.standardInput = input
    do {
        try task.run()
        if let data = payload { try input.fileHandleForWriting.write(contentsOf: data) }
        try input.fileHandleForWriting.close()
    } catch { return (false, "Could not launch the local runtime.") }
    let bytes = output.fileHandleForReading.readDataToEndOfFile()
    task.waitUntilExit()
    return (task.terminationStatus == 0, String(decoding: bytes, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines))
}

func connectToHost() -> URL? {
    let (ok, text) = helper("connect")
    guard ok, text.range(of: "^http://127\\.0\\.0\\.1:\(localPort)/\\?t=[A-Za-z0-9_-]{43}$",
                         options: .regularExpression) != nil else { return nil }
    return URL(string: text)
}

@MainActor
final class Onboarding: NSObject {
    let form = NSAlert()
    private let address = NSTextField(string: "http://127.0.0.1:8080/v1")
    private let model = NSTextField(string: "")
    private let context = NSComboBox()
    private let machine = NSButton(checkboxWithTitle: "Install the optional Debian computer (14 GB free required)", target: nil, action: nil)
    private let consent = NSButton(checkboxWithTitle: "I agree to the setup terms", target: nil, action: nil)

    override init() {
        super.init()
        form.messageText = preview ? "Set up Persistence Harness · Test build" : "Set up Persistence Harness"
        context.addItems(withObjectValues: ["32768", "65536", "131072"])
        context.stringValue = "32768"
        context.isEditable = true
        form.informativeText = "Enter the local server’s model ID. Choose or type the tokens available per request. Run Management can check this later. Setup downloads 1.34 GB for memory search and leaves your AI stopped."
        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 7
        let width: CGFloat = 440
        model.placeholderString = "Model ID from your server"
        for (title, field) in [("Local server", address), ("Model ID", model), ("Context size in tokens", context)] {
            stack.addArrangedSubview(NSTextField(labelWithString: title))
            stack.addArrangedSubview(field)
            field.widthAnchor.constraint(equalToConstant: width).isActive = true
        }
        stack.addArrangedSubview(machine)
        let hint = NSTextField(wrappingLabelWithString: "VM setup also downloads QEMU and Debian. It requires macOS 15 or later and Apple Command Line Tools. Enable Own computer when creating a run.")
        hint.widthAnchor.constraint(equalToConstant: width).isActive = true
        // NSAlert fixes the accessory size before the wrapping field receives its
        // final width. Measure the full hint now, including every wrapped line.
        hint.preferredMaxLayoutWidth = width
        let area = NSRect(x: 0, y: 0, width: width, height: 1000)
        let measured = hint.cell!.cellSize(forBounds: area)
        hint.heightAnchor.constraint(greaterThanOrEqualToConstant: ceil(measured.height) + 2).isActive = true
        hint.textColor = .secondaryLabelColor
        stack.addArrangedSubview(hint)
        let read = NSButton(title: "Read terms, privacy and licences…", target: self, action: #selector(terms))
        stack.addArrangedSubview(read)
        stack.addArrangedSubview(consent)
        stack.setCustomSpacing(12, after: read)
        for control in stack.arrangedSubviews {
            control.setContentCompressionResistancePriority(.required, for: .vertical)
        }
        // Reserve the full native button bounds, including bezel hit areas.
        for button in [machine, read, consent] {
            button.heightAnchor.constraint(greaterThanOrEqualToConstant: max(22, button.fittingSize.height)).isActive = true
        }
        stack.frame = NSRect(origin: .zero, size: stack.fittingSize)
        form.accessoryView = stack
        form.addButton(withTitle: "Install")
        form.addButton(withTitle: "Cancel")
        form.window.initialFirstResponder = model
        for field in [address, model, context] { field.target = self; field.action = #selector(validate) }
        consent.target = self
        consent.action = #selector(validate)
        NotificationCenter.default.addObserver(self, selector: #selector(validate),
            name: NSControl.textDidChangeNotification, object: nil)
        validate()
    }

    @objc private func terms() {
        if let folder = bundled?.appendingPathComponent("source/app/docs") {
            NSWorkspace.shared.open(folder)
        }
    }

    @objc private func validate() {
        form.buttons[0].isEnabled = consent.state == .on && !model.stringValue.trimmingCharacters(in: .whitespaces).isEmpty
            && (32768...2147483647).contains(Int(context.stringValue) ?? 0) && !address.stringValue.isEmpty
    }

    func run() -> Data? {
        guard form.runModal() == .alertFirstButtonReturn, consent.state == .on else { return nil }
        let config: [String: Any] = ["accepted":true, "url":address.stringValue,
            "model":model.stringValue, "context":Int(context.stringValue) ?? 0, "vm":machine.state == .on,
            "zone":TimeZone.current.identifier]
        return try? JSONSerialization.data(withJSONObject: config)
    }
}
