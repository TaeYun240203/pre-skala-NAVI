import Foundation
import UserNotifications
import SkalaCore

@MainActor
final class Notifier {
    private let center = UNUserNotificationCenter.current()
    var isForeground = true

    init() {
        Task { await removeLegacyNotifications(keepingLatest: true) }
    }

    func requestPermission() async {
        _ = try? await center.requestAuthorization(options: [.alert, .sound])
    }

    func notify(_ message: ChatMessage) {
        guard !isForeground, message.role == "agent", message.notify != "silent" else { return }
        let content = UNMutableNotificationContent()
        content.title = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? ""
        content.body = message.text
        content.sound = .default
        let request = UNNotificationRequest(identifier: "latest-agent-message", content: content, trigger: nil)
        center.add(request) { error in
            guard error == nil else { return }
            Task { await self.removeLegacyNotifications(keepingLatest: false) }
        }
    }

    private func removeLegacyNotifications(keepingLatest: Bool) async {
        let legacy = await center.deliveredNotifications().filter { $0.request.identifier.hasPrefix("msg-") }
        let latest = keepingLatest ? legacy.max { $0.date < $1.date }?.request.identifier : nil
        let outdated = legacy.map(\.request.identifier).filter { $0 != latest }
        if !outdated.isEmpty { center.removeDeliveredNotifications(withIdentifiers: outdated) }
    }
}
