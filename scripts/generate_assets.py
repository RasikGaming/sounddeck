"""CLI wrapper around cv2_audio_deck zero-CDN asset generators."""
import argparse

from cv2_audio_deck import (
    generate_banner_only,
    generate_color_pack,
    generate_theme_assets,
    parse_hex_color as parse_hex,
)


__all__ = ["generate_banner_only", "generate_color_pack", "generate_theme_assets", "parse_hex"]


def main():
    ap = argparse.ArgumentParser(description="Generate zero-CDN SoundDeck theme assets.")
    ap.add_argument("--color", default="#00E5FF")
    ap.add_argument("--theme", default="sounddeck")
    ap.add_argument("--out", default="assets")
    args = ap.parse_args()
    hashes = generate_theme_assets(hex_color=args.color.strip(), theme=args.theme.strip().lower(), out_dir=args.out)
    print(f"Generated theme '{args.theme}' ({args.color}) -> {args.out} ({len(hashes)} icons)")


if __name__ == "__main__":
    main()
