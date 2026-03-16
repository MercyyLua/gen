# Crimson Gen — Web Dashboard Setup

## Environment Variables

Add these to your hosting platform (Railway/Render):

```
TOKEN=your_discord_bot_token
DISCORD_CLIENT_ID=your_discord_app_client_id
DISCORD_CLIENT_SECRET=your_discord_app_client_secret
REDIRECT_URI=https://your-domain.com/callback
FLASK_SECRET=any_random_long_string
GUILD_ID=your_discord_server_id
STAFF_ROLE_IDS=1471515890225774663,1474815528538472538,1471918887934361690
DB_PATH=steam_bot.db
```

## Discord OAuth Setup

1. Go to https://discord.com/developers/applications
2. Select your bot application
3. Go to OAuth2 → General
4. Add redirect URI: `https://your-domain.com/callback`
5. Copy Client ID and Client Secret into env vars

## Features

### All Users (after Discord login)
- Overview stats (available accounts, total gens, today's gens)
- Your personal stats (gens today, total gens, referral bonus)
- Browse all available games with stock counts
- Generate your referral code
- Redeem someone else's referral code

### Staff Only
- View all accounts in stock with search
- Remove accounts from stock
- Download full stock.txt
- View and clear reported accounts

## Running Locally

```bash
pip install -r requirements.txt
python web.py        # web dashboard on port 5000
python gen_bot.py    # discord bot
```
