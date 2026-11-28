import SkalaCore
import SwiftUI

@MainActor
struct VaultAddSheet: View {
    let api: VaultAPI
    let existing: [VaultItem]
    let onSaved: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var form: VaultForm
    @State private var saving: Bool
    @State private var failure: String?
    @State private var replacing = false

    init(api: VaultAPI, existing: [VaultItem], onSaved: @escaping () -> Void) {
        self.api = api
        self.existing = existing
        self.onSaved = onSaved
        let shot = ShotState.current
        _form = State(initialValue: shot.map(ShotFixture.vaultForm) ?? VaultForm())
        _saving = State(initialValue: shot == .vaultAddSaving)
        _failure = State(initialValue: shot == .vaultAddFailed ? Self.otherFailure : nil)
    }

    private static let otherFailure = "넣지 못했어요. 연결을 확인하고 다시 저장해 주세요"

    var body: some View {
        let check = VaultRules.check(form)
        NavigationStack {
            Form {
                if let failure {
                    Section {
                        ErrorLine(text: failure).accessibilityIdentifier("vault.form.error")
                    }
                }
                VaultAddFields(form: $form, check: check)
            }
            .disabled(saving)
            .navigationTitle("추가")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("취소") { dismiss() }
                        .accessibilityIdentifier("vault.form.cancel")
                }
                ToolbarItem(placement: .confirmationAction) {
                    if saving {
                        ProgressView()
                    } else {
                        Button("저장") { confirmOrSave() }
                            .buttonStyle(.glassProminent)
                            .disabled(check.body == nil)
                            .accessibilityIdentifier("vault.form.save")
                    }
                }
            }
            .alert("이미 있는 항목을 바꿀까요?", isPresented: $replacing) {
                Button("바꾸기") { save() }
                    .accessibilityIdentifier("vault.replace.confirm")
                Button("취소", role: .cancel) {}
            } message: {
                Text("이 사이트에 넣어 둔 \(form.kind == .login ? "로그인" : "카드") 값이 새 값으로 바뀌어요.")
            }
            .task {
                if ShotState.current == .vaultAddReplace { replacing = true }
            }
        }
    }

    private func confirmOrSave() {
        guard ShotState.current == nil, !saving, let body = VaultRules.check(form).body else { return }
        failure = nil
        if existing.contains(where: { $0.site == body.site && $0.kind == body.kind }) {
            replacing = true
        } else {
            save()
        }
    }

    private func save() {
        guard ShotState.current == nil, !saving, let body = VaultRules.check(form).body else { return }
        saving = true
        failure = nil
        Task {
            defer { saving = false }
            do {
                _ = try await api.put(body)
                form = VaultForm()
                onSaved()
                dismiss()
            } catch HTTPError.status(401, _) {
                failure = "로그인을 확인하지 못했어요. 다시 로그인한 뒤 저장해 주세요"
            } catch HTTPError.status(503, _) {
                failure = "지금은 확인할 수 없어요. 잠시 뒤에 다시 해 주세요"
            } catch {
                failure = Self.otherFailure
            }
        }
    }
}

@MainActor
struct VaultAddFields: View {
    @Binding var form: VaultForm
    let check: VaultCheck

    var body: some View {
        Section {
            Picker("종류", selection: $form.kind) {
                Text("로그인").tag(VaultKind.login)
                Text("카드").tag(VaultKind.card)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .accessibilityIdentifier("vault.form.kind")
        }
        Section("사이트") {
            field("주소", prompt: "https://example.com", text: $form.site, field: .site,
                  id: "site", keyboard: .URL, type: .URL)
            field("이름", prompt: "예: 학교 포털", text: $form.label, field: .label, id: "label")
        }
        Section {
            if form.kind == .login {
                field("아이디", text: $form.username, field: .username, id: "username", type: .username)
                field("비밀번호", text: $form.password, field: .password, id: "password", secure: true, type: .password)
                field("OTP 시드", prompt: "선택", text: $form.totp, field: .totp, id: "totp", secure: true)
                Text("인증 앱의 비밀 키(base32)나 otpauth:// 주소를 넣어요. 6자리·30초·SHA-1만 받아요")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                if check.totpDropped {
                    Label("6자리·30초·SHA-1 OTP가 아니라서 OTP는 빼고 저장해요", systemImage: "info.circle")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .accessibilityIdentifier("vault.form.totpNote")
                }
                field("결제 비밀번호", prompt: "선택", text: $form.paymentPassword, field: .paymentPassword,
                      id: "paymentPassword", secure: true)
                Text("쿠팡 쿠페이처럼 결제할 때 따로 넣는 비밀번호예요")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            } else {
                field("카드 번호", prompt: "숫자만", text: $form.cardNumber, field: .cardNumber,
                      id: "cardNumber", keyboard: .numberPad, type: .creditCardNumber)
                field("유효기간", prompt: "MM/YY", text: $form.cardExpiry, field: .cardExpiry,
                      id: "cardExpiry", keyboard: .numbersAndPunctuation)
                field("CVC", text: $form.cardCvc, field: .cardCvc, id: "cardCvc", secure: true, keyboard: .numberPad)
                field("소유자 이름", prompt: "선택", text: $form.cardHolder, field: .cardHolder,
                      id: "cardHolder", type: .name)
            }
        } header: {
            Text(form.kind == .login ? "로그인 정보" : "카드 정보")
        } footer: {
            Text("값은 이 기기에 저장되지 않고, 넣은 뒤에는 다시 볼 수 없어요.")
        }
    }

    private func field(
        _ title: String, prompt: String = "필수", text: Binding<String>, field: VaultField,
        id: String, secure: Bool = false, keyboard: UIKeyboardType = .default,
        type: UITextContentType? = nil
    ) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            LabeledContent(title) {
                Group {
                    if secure {
                        SecureField(title, text: text, prompt: Text(prompt))
                    } else {
                        TextField(title, text: text, prompt: Text(prompt))
                    }
                }
                .labelsHidden()
                .multilineTextAlignment(.trailing)
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
                .keyboardType(keyboard)
                .textContentType(type)
                .accessibilityIdentifier("vault.form.\(id)")
            }
            if let error = check.errors[field] {
                ErrorLine(text: errorText(error))
            }
        }
    }

    private func errorText(_ error: VaultFieldError) -> String {
        switch error {
        case .site: return "https://로 시작하고 경로가 없는 주소예요"
        case .label: return "이름은 40자까지예요"
        case .tooLong: return "256자까지예요"
        case .cardNumber: return "카드 번호는 숫자 12 ~ 19자리예요"
        case .cardExpiry: return "유효기간은 MM/YY 꼴이에요"
        case .cardCvc: return "CVC는 숫자 3 ~ 4자리예요"
        case .totpSeed: return "base32 글자(A ~ Z, 2 ~ 7)만 넣을 수 있어요"
        case .otpauth: return "otpauth 주소에서 비밀 키를 찾지 못했어요"
        }
    }
}
