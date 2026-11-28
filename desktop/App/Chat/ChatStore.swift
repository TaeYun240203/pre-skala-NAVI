import Foundation
import Observation
import SkalaCore

struct PendingSend {
    let text: String
    let clientId: String
    let replyTo: Int?
}

@MainActor
@Observable
final class ChatStore {
    private let api: ChatAPI
    private var socket: ChatSocket?
    private var pollTask: Task<Void, Never>?
    private var sendTask: Task<Void, Never>?
    private var latestLoaded = false
    private var stopped = false
    private var loadingOlder = false
    private var gapRevision = 0

    var timeline = ChatTimeline()
    private(set) var navi = NaviStateSnapshot.idle
    private(set) var isSending = false
    var errorText: String?
    var hasOlder = true
    var pendingSend: PendingSend?
    var confirmingClear = false
    var isPreview = false
    private(set) var pendingGapAfter: Int?

    init(api: ChatAPI) {
        self.api = api
    }

    @discardableResult
    func loadLatest() async -> Bool {
        do {
            let messages = try await api.messages(limit: 50)
            guard !stopped else { return false }
            timeline.merge(messages)
            hasOlder = messages.count == 50
            latestLoaded = true
            errorText = nil
            log("chat", "loaded count=\(messages.count) max_id=\(timeline.maxID)")
            return true
        } catch {
            showReadError(error)
            return false
        }
    }

    func loadOlder() async {
        guard !isPreview, !stopped, !loadingOlder, hasOlder, timeline.minID > 0 else { return }
        loadingOlder = true
        defer { loadingOlder = false }
        do {
            let messages = try await api.messages(limit: 100, before: timeline.minID)
            guard !stopped else { return }
            timeline.merge(messages)
            hasOlder = messages.count == 100
            errorText = nil
        } catch {
            showReadError(error)
        }
    }

    func connect() {
        guard !stopped, socket == nil, pollTask == nil else { return }
        if let period = api.config.chatPollSeconds {
            pollTask = Task { [weak self] in
                await self?.refreshNavi()
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(period))
                    guard !Task.isCancelled else { break }
                    await self?.poll()
                }
            }
        } else {
            let socket = ChatSocket(url: api.config.chatSocketURL, client: api.client)
            socket.onEvent = { [weak self] event in
                Task { [weak self] in await self?.receive(event) }
            }
            self.socket = socket
            socket.connect()
        }
    }

    func disconnect() {
        stopped = true
        navi = NaviStateSnapshot.idle
        socket?.disconnect()
        socket = nil
        pollTask?.cancel()
        pollTask = nil
        sendTask?.cancel()
        sendTask = nil
    }

    func refreshNow() {
        if let socket {
            socket.reconnectNow()
        } else if pollTask != nil {
            Task { await poll() }
        }
    }

    private func receive(_ event: ChatSocketIncoming) async {
        guard !stopped else { return }
        switch event {
        case .naviState(let snapshot):
            applyNavi(snapshot)
        case .ready(let lastId, let snapshot):
            if let snapshot { applyNavi(snapshot) }
            log("chat", "ready last_id=\(lastId)")
            await retryGap()
            await catchUp(lastId: lastId)
        case .message(let message):
            await retryGap()
            guard !stopped else { return }
            if timeline.hasGap(before: message.id) {
                let after = timeline.maxID
                if await !catchUp(lastId: message.id) {
                    markGap(after: after)
                }
            }
            guard !stopped else { return }
            didMerge([message])
        case .other:
            break
        }
    }

    @discardableResult
    private func catchUp(lastId: Int) async -> Bool {
        guard !stopped else { return false }
        if !latestLoaded { return await loadLatest() }
        guard lastId > timeline.maxID else { return true }
        return await readAfter(timeline.maxID)
    }

    private func retryGap() async {
        guard !stopped, let after = pendingGapAfter else { return }
        let revision = gapRevision
        if await readAfter(after), revision == gapRevision { pendingGapAfter = nil }
    }

    private func markGap(after: Int) {
        pendingGapAfter = min(pendingGapAfter ?? after, after)
        gapRevision += 1
    }

    private func applyNavi(_ snapshot: NaviStateSnapshot) {
        guard !stopped, snapshot.revision > navi.revision else { return }
        navi = snapshot
    }

    private func refreshNavi() async {
        if let snapshot = try? await api.naviState() { applyNavi(snapshot) }
    }

    private func poll() async {
        guard !stopped else { return }
        async let avatar: Void = refreshNavi()
        await pollMessages()
        await avatar
    }

    private func pollMessages() async {
        guard !stopped else { return }
        await retryGap()
        guard !stopped else { return }
        if !latestLoaded {
            await loadLatest()
        } else {
            await readAfter(timeline.maxID, checkFirst: true)
        }
    }

    @discardableResult
    private func readAfter(_ after: Int, checkFirst: Bool = false) async -> Bool {
        var cursor = after
        do {
            while !stopped {
                let messages = try await api.messages(limit: 100, after: cursor)
                guard !stopped else { return false }
                if checkFirst, let first = messages.map(\.id).min(), timeline.hasGap(before: first),
                   await !readAfter(cursor) {
                    markGap(after: cursor)
                }
                guard !stopped else { return false }
                didMerge(messages)
                if messages.count < 100 {
                    errorText = nil
                    return true
                }
                guard let next = messages.map(\.id).max(), next > cursor else {
                    throw HTTPError.status(200, "이전 대화의 다음 페이지를 불러오지 못했어요.")
                }
                cursor = next
            }
        } catch {
            showReadError(error)
        }
        return false
    }

    private func showReadError(_ error: Error) {
        guard !stopped, !(error is CancellationError) else { return }
        errorText = error.localizedDescription
    }

    private func didMerge(_ messages: [ChatMessage]) {
        for message in timeline.merge(messages) {
            let role = message.role == "user" || message.role == "agent" ? message.role : "unknown"
            log("chat", "message id=\(message.id) role=\(role)")
        }
    }

    func send(_ text: String) -> Bool {
        guard !stopped, !isSending, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return false }
        if text.trimmingCharacters(in: .whitespacesAndNewlines) == "/clear" {
            confirmingClear = !isPreview
            return true
        }
        guard text.unicodeScalars.count <= 2_000 else {
            errorText = "메시지는 2,000자까지 보낼 수 있어요."
            return false
        }
        beginSend(PendingSend(text: text, clientId: UUID().uuidString.lowercased(), replyTo: nil))
        return true
    }

    func press(_ text: String, replyTo id: Int) {
        guard !stopped, !isSending, timeline.openButtonsMessageIDs.contains(id),
              timeline.messages.contains(where: { $0.id == id && $0.buttons.contains(text) }) else { return }
        beginSend(PendingSend(text: text, clientId: UUID().uuidString.lowercased(), replyTo: id))
    }

    func retrySend() {
        guard !stopped, !isSending, let pendingSend else { return }
        beginSend(pendingSend, retrying: true)
    }

    func discardPending() {
        pendingSend = nil
        errorText = nil
    }

    func clearHistory() async {
        guard !isPreview, !stopped, !isSending else { return }
        isSending = true
        defer { isSending = false }
        do {
            let cleared = try await api.clear()
            guard !stopped else { return }
            if let marker = cleared.message { didMerge([marker]) } else { timeline = ChatTimeline() }
            hasOlder = false
            pendingSend = nil
            errorText = nil
            log("chat", "cleared count=\(cleared.deleted)")
        } catch {
            guard !stopped else { return }
            errorText = (error as? HTTPError)?.localizedDescription ?? "대화를 지우지 못했어요."
        }
    }

    private func beginSend(_ send: PendingSend, retrying: Bool = false) {
        guard !isPreview else { return }
        isSending = true
        sendTask = Task { [weak self] in await self?.deliver(send, retrying: retrying) }
    }

    private func deliver(_ send: PendingSend, retrying: Bool) async {
        defer { isSending = false }
        let body = SendMessageBody(text: send.text, clientId: send.clientId, replyTo: send.replyTo)
        do {
            let message = try await sendWithRetry(body)
            guard !stopped else { return }
            didMerge([message])
            errorText = nil
            if retrying { pendingSend = nil }
        } catch HTTPError.status(409, _) where send.replyTo != nil {
            guard !stopped else { return }
            if retrying { discardPending() }
            await loadLatest()
        } catch is CancellationError {
            return
        } catch {
            guard !stopped else { return }
            let failure = (error as? HTTPError) ?? .transport
            pendingSend = send
            errorText = failure.localizedDescription
            log("chat", "send failed \(failure.logDescription)")
        }
    }

    private func sendWithRetry(_ body: SendMessageBody) async throws -> ChatMessage {
        for delay in [1, 2, 4] {
            do {
                return try await api.send(body)
            } catch HTTPError.transport {
                try await Task.sleep(for: .seconds(delay))
            }
        }
        return try await api.send(body)
    }
}
