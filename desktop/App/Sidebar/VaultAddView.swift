import SkalaCore
import SwiftUI

struct VaultFormPreview {
    let form: VaultForm
}

struct VaultAddView: View {
    let model: AppModel
    let existing: [VaultItem]
    let preview: VaultFormPreview?
    @State private var form = VaultForm()
    @State private var error: String?
    @State private var confirmReplacement = false
    @State private var saving = false
    @State private var saveTask: Task<Void, Never>?

    private var check: VaultCheck { VaultRules.check(form) }

    init(model: AppModel, existing: [VaultItem], preview: VaultFormPreview? = nil) {
        self.model = model
        self.existing = existing
        self.preview = preview
        _form = State(initialValue: preview?.form ?? VaultForm())
    }

    var body: some View {
        MacSheetView(title: "추가", footer: .form(onCancel: cancel, onSave: requestSave,
                                               canSave: check.body != nil, isSaving: saving)) {
            fields
        }
        .alert("이미 있는 항목을 바꿀까요?", isPresented: $confirmReplacement) {
            Button("바꾸기") {
                if let body = check.body { save(body) }
            }
            .accessibilityIdentifier("vault.replace.confirm")
            Button("취소", role: .cancel) {}
        } message: {
            let kind = form.kind == .login ? "로그인" : "카드"
            Text("이 사이트에 넣어 둔 \(kind) 값이 새 값으로 바뀌어요.")
        }
        .onDisappear(perform: erase)
    }

    private var fields: some View {
        Form {
            if let error { Section { ErrorLine(text: error).accessibilityIdentifier("vault.form.error") } }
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
                field("주소", "https://example.com", .site, $form.site, id: "site")
                field("이름", "예: 학교 포털", .label, $form.label, id: "label")
            }
            Section {
                if form.kind == .login {
                    field("아이디", "필수", .username, $form.username, id: "username")
                    field("비밀번호", "필수", .password, $form.password, id: "password", secure: true)
                    field("OTP 시드", "선택", .totp, $form.totp, id: "totp", secure: true)
                    Text("인증 앱의 비밀 키(base32)나 otpauth:// 주소를 넣어요. 6자리·30초·SHA-1만 받아요")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    if check.totpDropped {
                        Label("6자리·30초·SHA-1 OTP가 아니라서 OTP는 빼고 저장해요", systemImage: Symbols.info)
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                            .accessibilityIdentifier("vault.form.totpNote")
                    }
                    field("결제 비밀번호", "선택", .paymentPassword, $form.paymentPassword, id: "paymentPassword", secure: true)
                    Text("쿠팡 쿠페이처럼 결제할 때 따로 넣는 비밀번호예요")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                } else {
                    field("카드 번호", "숫자만", .cardNumber, $form.cardNumber, id: "cardNumber")
                    field("유효기간", "MM/YY", .cardExpiry, $form.cardExpiry, id: "cardExpiry")
                    field("CVC", "필수", .cardCvc, $form.cardCvc, id: "cardCvc", secure: true)
                    field("소유자 이름", "선택", .cardHolder, $form.cardHolder, id: "cardHolder")
                }
            } header: {
                Text(form.kind == .login ? "로그인 정보" : "카드 정보")
            } footer: {
                Text("값은 이 기기에 저장되지 않고, 넣은 뒤에는 다시 볼 수 없어요.")
            }
        }
        .formStyle(.grouped)
        .disabled(saving)
    }

    private func field(_ title: String, _ prompt: String, _ field: VaultField,
                       _ binding: Binding<String>, id: String, secure: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            LabeledContent(title) {
                Group {
                    if secure {
                        SecureField(title, text: binding, prompt: Text(prompt))
                    } else {
                        TextField(title, text: binding, prompt: Text(prompt))
                    }
                }
                .labelsHidden()
                .multilineTextAlignment(.trailing)
                .autocorrectionDisabled()
                .accessibilityIdentifier("vault.form.\(id)")
            }
            if let error = check.errors[field] {
                ErrorLine(text: message(for: error))
            }
        }
    }

    private func message(for error: VaultFieldError) -> String {
        switch error {
        case .site: "https://로 시작하고 경로가 없는 주소예요"
        case .label: "이름은 40자까지예요"
        case .tooLong: "256자까지예요"
        case .cardNumber: "카드 번호는 숫자 12 ~ 19자리예요"
        case .cardExpiry: "유효기간은 MM/YY 꼴이에요"
        case .cardCvc: "CVC는 숫자 3 ~ 4자리예요"
        case .totpSeed: "base32 글자(A ~ Z, 2 ~ 7)만 넣을 수 있어요"
        case .otpauth: "otpauth 주소에서 비밀 키를 찾지 못했어요"
        }
    }

    private func requestSave() {
        guard !saving, let body = check.body else { return }
        error = nil
        if existing.contains(where: { $0.site == body.site && $0.kind == body.kind }) {
            confirmReplacement = true
        } else {
            save(body)
        }
    }

    private func save(_ body: VaultPutBody) {
        guard !saving else { return }
        if preview != nil {
            cancel()
            return
        }
        saving = true
        saveTask = Task {
            defer { saving = false }
            do {
                _ = try await model.vault.put(body)
                try Task.checkCancellation()
                log("vault", "saved kind=\(body.kind)")
                form = VaultForm()
                model.profilePage = .vault
            } catch is CancellationError {
                return
            } catch {
                let failure = (error as? HTTPError) ?? .transport
                log("vault", "save failed \(failure.logDescription)")
                switch failure {
                case .status(401, _): self.error = "로그인을 확인하지 못했어요. 다시 로그인한 뒤 저장해 주세요"
                case .status(503, _): self.error = "지금은 확인할 수 없어요. 잠시 뒤에 다시 해 주세요"
                default: self.error = "넣지 못했어요. 연결을 확인하고 다시 저장해 주세요"
                }
            }
        }
    }

    private func cancel() {
        erase()
        model.profilePage = .vault
    }

    private func erase() {
        saveTask?.cancel()
        saveTask = nil
        form = VaultForm()
        error = nil
    }
}
