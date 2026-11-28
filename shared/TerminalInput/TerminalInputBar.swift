import SkalaCore
import SwiftUI

/// Sends each submitted line once to the current PTY, after native IME composition.
struct TerminalInputBar: View {
    @FocusState.Binding var focused: Bool
    let send: (String) -> Bool
    @State private var line = ""

    private var withinLimit: Bool { line.utf8.count < TerminalInput.maximumBytes }

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 8) {
                TextField("터미널 명령어", text: $line)
                    .font(.body.monospaced())
                    .textFieldStyle(.roundedBorder)
                    .autocorrectionDisabled()
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    .submitLabel(.go)
                    #endif
                    .focused($focused)
                    .onSubmit(submit)
                    .accessibilityIdentifier("panel.terminal.input")
                Button(action: submit) {
                    Image(systemName: "return")
                }
                .disabled(!withinLimit)
                .accessibilityLabel("터미널 입력 전송")
                .accessibilityIdentifier("panel.terminal.submit")
                Button("Ctrl+C") { _ = send("\u{03}") }
                    .keyboardShortcut("c", modifiers: .control)
                    .accessibilityLabel("실행 중인 명령 중단")
                    .accessibilityIdentifier("panel.terminal.interrupt")
            }
            if !withinLimit {
                Text("한 번에 16KB 미만으로 입력해 주세요.").font(.footnote)
            }
        }
    }

    private func submit() {
        guard withinLimit, send(line + "\r") else { return }
        line = ""
    }
}
