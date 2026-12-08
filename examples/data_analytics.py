from beamng_api import BeamNGClient

def main():
    with BeamNGClient() as client:
        print("Fetching the top 100 most downloaded mods...")
        # Fetching top 100 mods
        res = client.get_top_mods(limit=100)
        
        print(f"Total downloads for top 100: {sum(m.downloads for m in res.data):,}")
        
        # Export to CSV
        client.export_to_csv(res.data, filename="top_100_mods.csv")
        
        # Find the top 3 categories
        categories = {}
        for mod in res.data:
            categories[mod.category] = categories.get(mod.category, 0) + 1
            
        print("\nTop Categories in Top 100:")
        for cat, count in sorted(categories.items(), key=lambda x: x[1], reverse=True)[:3]:
            print(f"- {cat.title()}: {count} mods")

if __name__ == "__main__":
    main()
