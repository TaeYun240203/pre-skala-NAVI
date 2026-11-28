import SwiftUI

struct CharacterBadge: View {
    enum Placement {
        case island, row, card, hero

        var diameter: CGFloat {
            switch self {
            case .island: return 24
            case .row: return 32
            case .card: return 44
            case .hero: return 72
            }
        }
    }

    let placement: Placement

    var body: some View {
        Circle()
            .fill(Color("AccentColor"))
            .frame(width: placement.diameter, height: placement.diameter)
            .overlay {
                Image(systemName: "sparkle")
                    .resizable()
                    .scaledToFit()
                    .foregroundStyle(.white)
                    .padding(placement.diameter * 0.25)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("mr.skala")
            .accessibilityIdentifier("character")
    }
}
