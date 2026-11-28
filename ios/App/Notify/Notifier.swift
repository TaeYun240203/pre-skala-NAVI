import Foundation
import OSLog
import UserNotifications
import SkalaCore

@MainActor
final class Notifier {
    nonisolated static let messageIdentifier = "latest-agent-message"
    private let center = UNUserNotificationCenter.current()
    private let logger = Logger(subsystem: Bundle.main.bundleIdentifier ?? "NAVI", category: "notifications")

    init() {
        Task { await removeLegacyNotifications(keepingLatest: true) }
    }

    func requestPermission() async {
        do {
            _ = try await center.requestAuthorization(options: [.alert, .sound])
        } catch {
            logger.error("Chat notification permission request failed: \(error.localizedDescription, privacy: .private)")
        }
    }

    func notify(_ message: ChatMessage) {
        guard message.wantsChatAlert else { return }
        let content = UNMutableNotificationContent()
        content.title = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? ""
        content.body = message.text
        content.sound = .default
        let request = UNNotificationRequest(identifier: Self.messageIdentifier, content: content, trigger: nil)
        Task {
            do {
                try await center.add(request)
                await removeLegacyNotifications(keepingLatest: false)
            } catch {
                logger.error("Chat notification scheduling failed: \(error.localizedDescription, privacy: .private)")
            }
        }
    }

    private func removeLegacyNotifications(keepingLatest: Bool) async {
        let legacy = await center.deliveredNotifications().filter { $0.request.identifier.hasPrefix("msg-") }
        let latest = keepingLatest ? legacy.max { $0.date < $1.date }?.request.identifier : nil
        let outdated = legacy.map(\.request.identifier).filter { $0 != latest }
        if !outdated.isEmpty { center.removeDeliveredNotifications(withIdentifiers: outdated) }
    }
}
