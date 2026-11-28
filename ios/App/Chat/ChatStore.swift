import Foundation
import Observation
import SkalaCore

@MainActor
struct PendingSend {
    let text: String
    let clientId: String
    let replyTo: Int?
}

@MainActor
@Observable
final class ChatStore {
    var timeline = ChatTimeline()
    private(set) var navi = NaviStateSnapshot.idle
    var isSending = false
    var errorText: String?
    var hasOlder = true
    var pendingSend: PendingSend?
    var confirmingClear = false
    private(set) var pendingGapAfter: Int?
    private(set) var panelRequest: ChatMessage?

    private let api: ChatAPI
    private let http: HTTPClient
    private let config: AppConfig
    private let notifier: Notifier
    private var alerts = ChatAlertCursor()
    private var socket: ChatSocket?
    private var pollTimer: Task<Void, Never>?
    private var outgoing: Task<Void, Never>?
    private var loadedLatest = false
    private var loadingOlder = false
    private var polling = false
    private var gapRevision = 0
    private var disconnected = false

    private var canUseNetwork: Bool { !disconnected && ShotState.current == nil }

    init(api: ChatAPI, http: HTTPClient, config: AppConfig, notifier: Notifier) {
        self.api = api
        self.http = http
        self.config = config
        self.notifier = notifier
    }

    func loadLatest() async {
        guard canUseNetwork else { return }
        do {
            let page = try await api.messages(limit: 50)
            guard canUseNetwork else { return }
            let added = timeline.merge(page)
            if loadedLatest { notifyLatest(from: added) }
            hasOlder = page.count >= 50
            loadedLatest = true
            errorText = nil
        } catch {
            reportReadError(error)
        }
    }

    func loadOlder() async {
        guard canUseNetwork, hasOlder, !loadingOlder, !timeline.messages.isEmpty else { return }
        loadingOlder = true
        defer { loadingOlder = false }
        do {
            let page = try await api.messages(limit: 100, before: timeline.minID)
            guard canUseNetwork else { return }
            timeline.merge(page)
            hasOlder = page.count >= 100
            errorText = nil
        } catch {
            reportReadError(error)
        }
    }

    func connect() {
        guard canUseNetwork, socket == nil, pollTimer == nil else { return }
        if let seconds = config.chatPollSeconds {
            pollTimer = Task { [weak self] in
                while !Task.isCancelled {
                    await self?.poll()
                    do { try await Task.sleep(for: .seconds(seconds)) } catch { return }
                }
            }
        } else {
            let socket = ChatSocket(url: config.chatSocketURL, http: http)
            self.socket = socket
            socket.onEvent = { [weak self, weak socket] event in
                guard let self, let socket, self.socket === socket else { return }
                if case let .naviState(snapshot) = event {
                    if snapshot.revision > self.navi.revision { self.navi = snapshot }
                    return
                }
                if case let .ready(_, snapshot) = event { self.navi = snapshot ?? .idle }
                Task { @MainActor in
                    guard self.socket === socket else { return }
                    await self.recoverGap()
                    switch event {
                    case let .ready(lastId, _): await self.catchUp(lastId)
                    case let .message(message): await self.receive(message)
                    case .naviState, .other: break
                    }
                }
            }
            socket.connect()
        }
    }

    func disconnect() {
        disconnected = true
        navi = .idle
        socket?.disconnect()
        socket = nil
        pollTimer?.cancel()
        pollTimer = nil
        outgoing?.cancel()
    }

    func refreshNow() {
        if pollTimer != nil {
            Task { await poll() }
        } else {
            socket?.reconnectNow()
        }
    }

    private func poll() async {
        guard !polling else { return }
        polling = true
        defer { polling = false }
        async let stateRefresh: Void = refreshNaviState()
        await recoverGap()
        if loadedLatest {
            _ = await readAfter(timeline.maxID, isPoll: true)
        } else {
            await loadLatest()
        }
        await stateRefresh
    }

    private func refreshNaviState() async {
        guard canUseNetwork, let snapshot = try? await api.naviState(), canUseNetwork else { return }
        navi = snapshot
    }

    private func catchUp(_ lastId: Int) async {
        if !loadedLatest {
            await loadLatest()
        } else if lastId > timeline.maxID {
            _ = await readAfter(timeline.maxID)
        }
    }

    private func receive(_ message: ChatMessage) async {
        guard canUseNetwork else { return }
        // A live event can already be in history after a concurrent catch-up.
        notifyLatest(from: [message])
        if timeline.hasGap(before: message.id) {
            let after = timeline.maxID
            if !loadedLatest {
                await loadLatest()
                if !loadedLatest { markGap(after) }
            } else if !(await readAfter(after)) {
                markGap(after)
            }
        }
        guard canUseNetwork else { return }
        for added in timeline.merge([message]) {
            if added.role == "agent", added.panel != nil { panelRequest = added }
        }
    }

    private func notifyLatest(from messages: [ChatMessage]) {
        if let alert = alerts.takeLatest(from: messages) { notifier.notify(alert) }
    }

    private func recoverGap() async {
        guard let after = pendingGapAfter else { return }
        let revision = gapRevision
        if await readAfter(after), revision == gapRevision { pendingGapAfter = nil }
    }

    private func markGap(_ after: Int) {
        pendingGapAfter = min(after, pendingGapAfter ?? after)
        gapRevision += 1
    }

    private func readAfter(_ after: Int, isPoll: Bool = false) async -> Bool {
        var cursor = after
        var newestAlert: ChatMessage?
        defer {
            if canUseNetwork, let newestAlert { notifyLatest(from: [newestAlert]) }
        }
        do {
            while canUseNetwork && !Task.isCancelled {
                let page = try await api.messages(limit: 100, after: cursor)
                guard canUseNetwork else { return false }
                if isPoll, let first = page.first, timeline.hasGap(before: first.id) {
                    let gapStart = timeline.maxID
                    if !(await readAfter(gapStart)) { markGap(gapStart) }
                }
                guard canUseNetwork else { return false }
                let added = timeline.merge(page)
                if let newest = added.last(where: \.wantsChatAlert),
                   newestAlert.map({ newest.id > $0.id }) ?? true {
                    newestAlert = newest
                }
                errorText = nil
                if page.count < 100 { return true }
                guard let next = page.map(\.id).max(), next > cursor else {
                    throw HTTPError.status(200, "서버 응답을 읽을 수 없어요.")
                }
                cursor = next
            }
        } catch {
            reportReadError(error)
        }
        return false
    }

    private func reportReadError(_ error: Error) {
        if Task.isCancelled { return }
        errorText = (error as? HTTPError)?.text(or: "대화를 불러오지 못했어요.")
            ?? "대화를 불러오지 못했어요."
    }

    @discardableResult
    func send(_ text: String) -> Bool {
        guard canUseNetwork, !isSending, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return false }
        if text.trimmingCharacters(in: .whitespacesAndNewlines) == "/clear" {
            confirmingClear = true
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
        guard canUseNetwork, !isSending, timeline.openButtonsMessageIDs.contains(id),
              timeline.messages.contains(where: { $0.id == id && $0.buttons.contains(text) }) else { return }
        beginSend(PendingSend(text: text, clientId: UUID().uuidString.lowercased(), replyTo: id))
    }

    func sendSignupAnswer(_ body: SendMessageBody) async throws {
        guard canUseNetwork else { throw CancellationError() }
        let sent = try await api.send(body)
        guard canUseNetwork else { throw CancellationError() }
        timeline.merge([sent])
    }

    func retrySend() {
        guard canUseNetwork, !isSending, let pendingSend else { return }
        beginSend(pendingSend)
    }

    func discardPending() {
        pendingSend = nil
        errorText = nil
    }

    func clearHistory() async {
        guard canUseNetwork, !isSending else { return }
        isSending = true
        defer { isSending = false }
        do {
            let cleared = try await api.clear()
            guard canUseNetwork else { return }
            if let marker = cleared.message { timeline.merge([marker]) } else { timeline = ChatTimeline() }
            hasOlder = false
            pendingSend = nil
            errorText = nil
        } catch {
            errorText = (error as? HTTPError)?.text(or: "대화를 지우지 못했어요.") ?? "대화를 지우지 못했어요."
        }
    }

    private func beginSend(_ message: PendingSend) {
        isSending = true
        outgoing = Task { [weak self] in await self?.transmit(message) }
    }

    private func transmit(_ message: PendingSend) async {
        defer {
            isSending = false
            outgoing = nil
        }
        let body = SendMessageBody(text: message.text, clientId: message.clientId, replyTo: message.replyTo)
        let waits: [Duration] = [.seconds(1), .seconds(2), .seconds(4)]
        for attempt in 0...waits.count {
            do {
                try Task.checkCancellation()
                let sent = try await api.send(body)
                try Task.checkCancellation()
                timeline.merge([sent])
                errorText = nil
                if pendingSend?.clientId == message.clientId { pendingSend = nil }
                return
            } catch HTTPError.transport where attempt < waits.count {
                do { try await Task.sleep(for: waits[attempt]) } catch { return }
            } catch HTTPError.status(409, _) where message.replyTo != nil {
                if pendingSend?.clientId == message.clientId { discardPending() }
                errorText = nil
                await loadLatest()
                return
            } catch {
                guard !Task.isCancelled else { return }
                pendingSend = message
                let fallback = "보내지 못했어요. 연결을 확인해 주세요."
                errorText = (error as? HTTPError)?.text(or: fallback) ?? fallback
                return
            }
        }
    }
}
