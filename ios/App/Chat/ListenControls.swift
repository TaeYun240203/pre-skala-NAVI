import SwiftUI
import UIKit
import SkalaCore

@MainActor
struct ListenControls: View {
    let listening: ListeningController
    let capture: AudioCapture
    @State private var settingsPermission: String?

    private var micOn: Bool { listening.state == .listening && listening.micPermission == .granted }
    private var locationOn: Bool { listening.locationWanted && listening.locationPermission == .granted }

    var body: some View {
        if listening.state != .off || listening.micPermission == .denied {
            VStack(alignment: .leading, spacing: Space.xs) {
                HStack(alignment: .top, spacing: Space.s) {
                    if listening.isRecording { signal }
                    Spacer(minLength: 0)
                    VStack(alignment: .trailing, spacing: Space.xs) {
                        Toggle(isOn: micBinding.animation(.snappy)) {
                            Label("마이크", systemImage: micOn ? "mic.fill" : "mic.slash")
                                .labelStyle(.iconOnly)
                        }
                        .accessibilityIdentifier("listen.mic")
                        Toggle(isOn: locationBinding.animation(.snappy)) {
                            Label("위치", systemImage: locationOn ? "location.fill" : "location.slash")
                                .labelStyle(.iconOnly)
                        }
                        .accessibilityIdentifier("listen.location")
                    }
                    .toggleStyle(.switch)
                    .fixedSize()
                    .tint(.accentColor)
                }
                statusNote
            }
            .padding(.bottom, Space.s)
            .alert("권한을 켤까요?", isPresented: Binding(
                get: { settingsPermission != nil },
                set: { if !$0 { settingsPermission = nil } }
            )) {
                Button("설정 열기") {
                    if let url = URL(string: UIApplication.openSettingsURLString) {
                        UIApplication.shared.open(url)
                    }
                }
                .accessibilityIdentifier("listen.openSettings")
                Button("취소", role: .cancel) {}
            } message: {
                Text("설정에서 \(settingsPermission ?? "") 권한을 켤 수 있어요.")
            }
        }
    }

    private var signal: some View {
        HStack(alignment: .center, spacing: Space.s) {
            TimelineView(.animation(minimumInterval: 0.15, paused: ShotState.current != nil)) { _ in
                let bars = ShotState.current == nil ? capture.meterBars() : ShotFixture.liveBars
                HStack(spacing: 2) {
                    ForEach(bars.indices, id: \.self) { index in
                        Capsule()
                            .fill(Color.accentColor)
                            .frame(width: 2, height: max(2, CGFloat(bars[index]) * 2))
                    }
                }
            }
            .accessibilityHidden(true)
            let keywords = listening.keywords
            let text = keywords.isEmpty ? LiveCardRules.situation(listening.stateSummary) : keywords.joined(separator: " · ")
            Text(text.isEmpty ? "듣는 중" : text)
                .font(.footnote)
                .foregroundStyle(.secondary)
                .lineLimit(2)
                .accessibilityIdentifier("listen.keywords")
        }
        .frame(minHeight: Size.hit, alignment: .leading)
    }

    private var micBinding: Binding<Bool> {
        Binding(get: { micOn }, set: { on in
            guard ShotState.current == nil else { return }
            listening.setMicOn(on)
            if on && listening.micPermission == .denied { settingsPermission = "마이크" }
        })
    }

    private var locationBinding: Binding<Bool> {
        Binding(get: { locationOn }, set: { on in
            guard ShotState.current == nil else { return }
            listening.setLocationOn(on)
            if on && listening.locationPermission == .denied { settingsPermission = "위치" }
        })
    }

    @ViewBuilder private var statusNote: some View {
        if listening.state == .rejected {
            ErrorLine(text: "듣기 서버가 연결을 거절했어요: \(listening.rejection ?? "")")
                .accessibilityIdentifier("listen.note")
        } else if let note {
            Label(note, systemImage: "info.circle")
                .font(.footnote)
                .foregroundStyle(.secondary)
                .accessibilityIdentifier("listen.note")
        }
    }

    private var note: String? {
        if listening.micPermission == .denied { return "마이크 권한이 없어요. 켜면 설정으로 가요" }
        if listening.locationPermission == .denied { return "위치 권한이 없어요. 켜면 설정으로 가요" }
        if listening.state == .listening && !listening.isRecording {
            return "전화나 다른 앱이 마이크를 쓰는 동안 잠시 멈췄어요"
        }
        if !micOn && !locationOn { return "앱을 닫으면 새 메시지 알림이 늦을 수 있어요" }
        return nil
    }
}
