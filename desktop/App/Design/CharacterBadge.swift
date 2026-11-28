import SwiftUI

struct CharacterBadge: View {
    enum Placement {
        case island, row, card, hero

        var diameter: CGFloat {
            switch self {
            case .island: 24
            case .row: 32
            case .card: 44
            case .hero: 72
            }
        }
    }

    let placement: Placement

    var body: some View {
        Circle()
            .fill(Palette.accent)
            .frame(width: placement.diameter, height: placement.diameter)
            .overlay {
                Image(systemName: Symbols.character)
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
