// Render the actual first-launch controls off screen. Do not change consent or install.
import AppKit

@main
struct SetupLayoutCheck {
    @MainActor static func main() {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        for name in [NSAppearance.Name.aqua, .darkAqua] {
            app.appearance = NSAppearance(named: name)
            let setup = Onboarding()
            let alert = setup.form
            alert.layout()
            let panel = alert.window.contentView!
            panel.layoutSubtreeIfNeeded()
            let view = alert.accessoryView!
            func controls(_ node: NSView) -> [NSButton] {
                if let button = node as? NSButton { return [button] }
                return node.subviews.flatMap(controls)
            }
            let buttons = controls(view)
            let read = buttons.first { $0.title.hasPrefix("Read terms") }!
            let consent = buttons.first { $0.title.hasPrefix("I agree") }!
            let bounds = consent.convert(consent.bounds, to: view)
            let other = read.convert(read.bounds, to: view)
            let gap = max(bounds.minY - other.maxY, other.minY - bounds.maxY)
            print(name.rawValue, "terms button", other, "checkbox", bounds, "gap", gap)
            if gap < 6 || bounds.height < 16 || other.height < 20 || !view.bounds.contains(bounds) || consent.state != .off ||
                !consent.isEnabled || alert.buttons[0].isEnabled {
                print("Controls overlap, clip or have incorrect defaults.")
                exit(1)
            }
            // Test the box and the label through the complete alert's actual hit-testing path.
            for x in [8.0, 40.0, 110.0] {
                let point = consent.convert(NSPoint(x: x, y: consent.bounds.midY), to: panel.superview)
                guard let hit = panel.hitTest(point), hit == consent || hit.isDescendant(of: consent) else {
                    print("Blocked click at", point)
                    exit(1)
                }
            }
        }
        print("Setup layout, checkbox hit areas and disabled Install verified")
    }
}
