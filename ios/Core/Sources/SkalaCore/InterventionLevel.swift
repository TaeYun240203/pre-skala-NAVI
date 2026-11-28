public enum InterventionLevel: String, CaseIterable {
    case veryLow, low, normal, high, veryHigh

    public var number: Int { (Self.allCases.firstIndex(of: self) ?? 2) + 1 }

    public var title: String {
        switch self {
        case .veryLow: return "아주 가끔"
        case .low: return "가끔"
        case .normal: return "보통"
        case .high: return "자주"
        case .veryHigh: return "가장 자주"
        }
    }

    public var displayValue: String { "\(number)단계 · \(title)" }
}
