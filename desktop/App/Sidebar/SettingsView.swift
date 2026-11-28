import SwiftUI

struct SettingsView: View {
    var preview = false
    @AppStorage("settings.quietStart") private var quietStart = "23:00"
    @AppStorage("settings.quietEnd") private var quietEnd = "07:00"
    @State private var previewQuietStart = "23:00"
    @State private var previewQuietEnd = "07:00"

    var body: some View {
        Form {
            Section {
                HStack(spacing: Space.s) {
                    Spacer(minLength: 0)
                    DatePicker("시작", selection: time(preview ? $previewQuietStart : $quietStart), displayedComponents: .hourAndMinute)
                        .labelsHidden()
                        .accessibilityIdentifier("proactive.quietStart")
                    Text("~").foregroundStyle(.secondary).accessibilityHidden(true)
                    DatePicker("끝", selection: time(preview ? $previewQuietEnd : $quietEnd), displayedComponents: .hourAndMinute)
                        .labelsHidden()
                        .accessibilityIdentifier("proactive.quietEnd")
                    Spacer(minLength: 0)
                }
            } header: {
                Text("방해하지 않을 시간")
            } footer: {
                Text("이 시간에는 먼저 말을 걸지 않아요.")
            }
        }
        .formStyle(.grouped)
    }

    private func time(_ settingsValue: Binding<String>) -> Binding<Date> {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "HH:mm"
        return Binding(get: { formatter.date(from: settingsValue.wrappedValue) ?? Date() },
                       set: { settingsValue.wrappedValue = formatter.string(from: $0) })
    }
}
