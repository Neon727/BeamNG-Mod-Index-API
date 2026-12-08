import discord
from discord.ext import commands
from beamng_api import AsyncBeamNGClient

# Setup bot
bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())

@bot.command()
async def mod(ctx, mod_id: int):
    """Fetches a mod by ID and sends it as an embed."""
    await ctx.send(f"Fetching mod `{mod_id}`...")
    
    async with AsyncBeamNGClient() as client:
        try:
            mod = await client.get_mod(mod_id)
            
            embed = discord.Embed(
                title=mod.title,
                url=mod.mod_url,
                description=f"By **{mod.author}**",
                color=0x4caf50
            )
            if mod.image_url:
                embed.set_thumbnail(url=mod.image_url)
            
            embed.add_field(name="Category", value=mod.category.title(), inline=True)
            embed.add_field(name="Downloads", value=f"{mod.downloads:,}", inline=True)
            
            if mod.details:
                embed.add_field(name="Version", value=mod.details.current_version_name, inline=True)
                if mod.details.download_url:
                    embed.add_field(name="Direct Download", value=f"[Click Here]({mod.details.download_url})", inline=False)
            
            await ctx.send(embed=embed)
        except Exception as e:
            await ctx.send(f"Error: Could not find mod `{mod_id}`.")

# bot.run("YOUR_TOKEN_HERE")
