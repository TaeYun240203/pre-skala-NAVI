import Foundation
import UserNotifications
import SkalaCore

@MainActor
final class Notifier {
    private let center = UNUserNotificationCenter.current()
    var isForeground = true

    func requestPermission() async {
        _ = try? await center.requestAuthorization(options: [.alert, .sound])
    }

    func notify(_ message: ChatMessage) {
        guard !isForeground, message.role == "agent", message.notify != "silent" else { return }
        let content = UNMutableNotificationContent()
        content.title = Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? ""
        content.body = message.text
        content.sound = .default
        let request = UNNotificationRequest(identifier: "msg-\(message.id)", content: content, trigger: nil)
        center.add(request, withCompletionHandler: nil)
    }
}
