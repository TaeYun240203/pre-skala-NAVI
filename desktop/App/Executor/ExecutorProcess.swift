import DeskCore
import Foundation

@MainActor
final class ExecutorProcess {
    private enum Output: Sendable {
        case bytes(Data), end, exit(Int32)
    }

    private let path: String
    private let serverURL: String
    private let token: String
    private let onLine: (Data) -> Void
    private let onClosed: (Int32) -> Void
    private var process: Process?
    private var input: FileHandle?
    private var output: FileHandle?
    private var stream: AsyncStream<Output>.Continuation?
    private var reader: Task<Void, Never>?

    var pid: Int32 { process?.processIdentifier ?? 0 }

    init(path: String, serverURL: String, token: String,
         onLine: @escaping (Data) -> Void, onClosed: @escaping (Int32) -> Void) {
        self.path = path
        self.serverURL = serverURL
        self.token = token
        self.onLine = onLine
        self.onClosed = onClosed
    }

    func start() throws {
        let child = Process()
        let stdin = Pipe()
        let stdout = Pipe()
        let (events, continuation) = AsyncStream<Output>.makeStream()
        child.executableURL = URL(fileURLWithPath: path)
        child.arguments = []
        child.environment = environment()
        child.standardInput = stdin
        child.standardOutput = stdout
        child.terminationHandler = { child in
            continuation.yield(.exit(child.terminationStatus))
        }
        try child.run()

        process = child
        input = stdin.fileHandleForWriting
        output = stdout.fileHandleForReading
        stream = continuation
        output?.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty {
                continuation.yield(.end)
                handle.readabilityHandler = nil
            } else {
                continuation.yield(.bytes(data))
            }
        }

        reader = Task { [weak self] in
            var splitter = LineSplitter()
            for await event in events {
                guard !Task.isCancelled, let self else { return }
                switch event {
                case .bytes(let data):
                    let dropped = splitter.droppedCount
                    for line in splitter.feed(data) { onLine(line) }
                    for _ in dropped..<splitter.droppedCount { log("executor", "oversized line") }
                case .end:
                    onClosed(-1)
                    return
                case .exit(let code):
                    onClosed(code)
                    return
                }
            }
        }
    }

    private func environment() -> [String: String] {
        var values = ProcessInfo.processInfo.environment
        // Finder에서 띄우면 PATH에 uv가 없다. 실행기는 `uv run --script`로 돈다.
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        values["PATH"] = ["\(home)/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", values["PATH"] ?? "/usr/bin:/bin"]
            .joined(separator: ":")
        values["PYTHONDONTWRITEBYTECODE"] = "1"  // 앱 묶음 안에 __pycache__를 쓰지 않는다
        values["SERVER_URL"] = serverURL
        values["ACCESS_TOKEN"] = token
        return values
    }

    func write(_ data: Data) throws {
        guard let input else { throw CocoaError(.fileWriteUnknown) }
        try input.write(contentsOf: data)
    }

    func close() {
        if let input { try? input.close() }
        input = nil
        reader?.cancel()
        reader = nil
        stream?.finish()
        stream = nil
        output?.readabilityHandler = nil
        output = nil
        process?.terminationHandler = nil
        if let process, process.isRunning { process.terminate() }
        process = nil
    }
}
