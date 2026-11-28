import SwiftUI

struct CharacterBadge: View {
    enum Placement {
        case row, card, hero

        var diameter: CGFloat {
            switch self {
            case .row: 32
            case .card: 44
            case .hero: 72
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
