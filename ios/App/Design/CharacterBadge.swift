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
        Image("Character")
            .resizable()
            .scaledToFit()
            .frame(width: placement.diameter, height: placement.diameter)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("NAVI")
            .accessibilityIdentifier("character")
    }
}
