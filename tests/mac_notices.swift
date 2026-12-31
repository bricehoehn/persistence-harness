// No network or user preferences. Compile with macos/LocalUpdates.swift.
import AppKit

@main
struct NoticeCheck {
    @MainActor static func main() throws {
        func check(_ tag: String, draft: Bool = false, preview: Bool = false) throws -> String? {
            let release = LocalUpdates.Release(tag_name: tag, draft: draft, prerelease: preview)
            return try release.newer(than: "1.2.2")
        }
        let newer = try check("v1.2.10")
        precondition(newer == "1.2.10")
        let update = try check("v1.3.0")
        precondition(update == "1.3.0")
        for tag in ["v1.2.2", "v1.2.1", "v1.0.99"] {
            let next = try check(tag)
            precondition(next == nil)
        }
        for (tag, draft, preview) in [("v1.3.0", true, false), ("v1.3.0", false, true),
                                      ("v1.3.0-rc", false, false), ("v1.3.0/path", false, false)] {
            do {
                _ = try check(tag, draft: draft, preview: preview)
                fatalError("Unexpected release accepted")
            } catch URLError.cannotParseResponse {}
        }
        print("Source update version checks passed.")
    }
}
