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
        Image("Character")
            .resizable()
            .scaledToFit()
            .frame(width: placement.diameter, height: placement.diameter)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("나비")
            .accessibilityIdentifier("character")
    }
}
