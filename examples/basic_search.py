from beamng_api import BeamNGClient

def main():
    with BeamNGClient() as client:
        print("Searching for 'civetta'...\n")
        results = client.search("civetta")
        
        for mod in results[:5]:
            # Notice how we use dot notation thanks to Pydantic!
            print(f"[{mod.id}] {mod.title} by {mod.author}")
            print(f"    Downloads: {mod.downloads:,}")
            print(f"    URL: {mod.mod_url}\n")

if __name__ == "__main__":
    main()
