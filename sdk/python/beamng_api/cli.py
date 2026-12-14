import argparse
import sys
from .client import BeamNGClient


def main():
    parser = argparse.ArgumentParser(description="BeamNG Mod Index CLI")
    subparsers = parser.add_subparsers(dest="command")

    # Command: search
    search_parser = subparsers.add_parser("search", help="Search for mods")
    search_parser.add_argument("query", type=str, help="Search query (e.g., 'honda')")

    # Command: get
    get_parser = subparsers.add_parser("get", help="Get details for a specific mod ID")
    get_parser.add_argument("mod_id", type=int, help="The BeamNG Mod ID")

    # Command: download
    dl_parser = subparsers.add_parser("download", help="Download a mod directly")
    dl_parser.add_argument("mod_id", type=int, help="The BeamNG Mod ID")
    dl_parser.add_argument("--dir", type=str, default=".", help="Directory to save the .zip file")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    client = BeamNGClient()

    if args.command == "search":
        print(f"Searching for '{args.query}'...")
        results = client.search(args.query)
        for mod in results[:10]:
            print(f"[{mod.id}] {mod.title} by {mod.author} ({mod.downloads:,} DLs)")

    elif args.command == "get":
        mod = client.get_mod(args.mod_id)
        print(f"Title: {mod.title}")
        print(f"Author: {mod.author}")
        print(f"Downloads: {mod.downloads:,}")
        print(f"Mod URL: {mod.mod_url}")
        if mod.details:
            print(f"First Release Date: {mod.details.first_release_date}")
            print(f"Last Update: {mod.details.last_update_date}")
            print(f"Version: {mod.details.current_version_name}")
            print(f"Rating: {mod.details.rating_average} ({mod.details.rating_count} votes)")
            print(f"Download URL: {mod.details.download_url}")

    elif args.command == "download":
        def on_progress(downloaded, total, percent):
            if total > 0:
                mb = downloaded / (1024 * 1024)
                total_mb = total / (1024 * 1024)
                print(f"\rDownloading: {mb:.2f}/{total_mb:.2f} MiB ({percent:.1f}%)", end="", flush=True)
            else:
                mb = downloaded / (1024 * 1024)
                print(f"\rDownloading: {mb:.2f} MiB", end="", flush=True)

        filepath = client.download_mod(
            args.mod_id,
            save_directory=args.dir,
            progress_callback=on_progress,
        )
        print(f"\nSaved to {filepath}")


if __name__ == "__main__":
    main()
