import Darwin
import Foundation

// Wait for the window, microphone and single-instance lock to close. The stage
// is a sibling of the installed bundle so the swap is atomic on the same volume.
let args = CommandLine.arguments
guard args.count == 4, let parent = Int32(args[1]), parent > 1 else { exit(2) }
let app = URL(fileURLWithPath: args[2]).standardizedFileURL
let stage = URL(fileURLWithPath: args[3]).standardizedFileURL
guard app.pathExtension == "app", stage.lastPathComponent.hasPrefix(".odette-update-"),
      stage.lastPathComponent.hasSuffix("-install"),
      app.deletingLastPathComponent().path == stage.deletingLastPathComponent().path else { exit(2) }
let candidate = stage.appendingPathComponent("Odette Stream.app")
let files = FileManager.default

func launch() -> Bool {
    let open = Process()
    open.executableURL = URL(fileURLWithPath: "/usr/bin/open")
    open.arguments = ["-n", app.path]
    do {
        try open.run()
        open.waitUntilExit()
        return open.terminationStatus == 0
    } catch { return false }
}

func reportFailure() {
    let support = files.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Odette Stream")
    try? files.createDirectory(at: support, withIntermediateDirectories: true)
    try? Data().write(to: support.appendingPathComponent("update-failed"), options: .atomic)
}

for _ in 0..<600 {
    if kill(parent, 0) != 0 && errno == ESRCH { break }
    usleep(100_000)
}
guard kill(parent, 0) != 0 && errno == ESRCH else {
    reportFailure()
    try? files.removeItem(at: stage)
    exit(1)
}
guard renamex_np(app.path, candidate.path, UInt32(RENAME_SWAP)) == 0 else {
    reportFailure()
    _ = launch()
    try? files.removeItem(at: stage)
    exit(1)
}
if !launch() {
    reportFailure()
    guard renamex_np(app.path, candidate.path, UInt32(RENAME_SWAP)) == 0 else { exit(1) }
    _ = launch()
}
try? files.removeItem(at: stage)
