# Orbital Media Station

Modular, declarative Docker Compose media stack with config-as-code automation, drift detection, and optional Cloudflare Tunnel/Access edge integration.

> *Attribution:* Originally forked from [DonMcD's `ultimate-plex-stack`](https://github.com/DonMcD/ultimate-plex-stack) (MIT License — see [`LICENSE`](LICENSE)) and evolved into a generic, instance-agnostic engine. Keep personal instance config (`.env.config`) and custom web UI (`site/`) in a separate private repo (synced via `make instance-sync`).

Currently you can choose from the **Basic** or the **Advanced** compose

## Overview

**Basic Compose** Includes:

- **Plex:** Media server for streaming movies and TV shows.
- **Radarr:** Movie management and automation.
- **Sonarr:** TV show management and automation.
- **Prowlarr:** Indexer manager for Radarr and Sonarr.
- **Overseerr:** Request management and monitoring for Plex.
- **Qbittorrent:** BitTorrent client with VPN support.

**Advanced Compose** Includes:

- **Plex:** Media server for streaming movies and TV shows.
- **Radarr:** Movie management and automation.
- **Sonarr:** TV show management and automation.
- **Prowlarr:** Indexer manager for Radarr and Sonarr.
- **Overseerr:** Request management and monitoring for Plex.
- **Qbittorrent:** BitTorrent client with VPN support.
- **Tdarr:** Pre-transcodes your media to decrease file sizes
- **Membarr:** Invite users to your Plex via discord
- **Tautulli:** Analytics and monitoring for Plex.
- **Bazarr:** Subtitle management for movies and TV shows.
- **Autobrr:** Used to grab torrents immediately as they are released.
- **Readarr:** Used to grab books and audiobooks.
- **Lidarr:** Used to grab music.
- **Flaresolverr:** Used as a proxy server to bypass Cloudflare and DDoS-GUARD protection.
- **Dozzle:** Used to view the logs of any container.
- **Wizarr:** Used to create links that can be sent to users so they can be invited to your media server.
- **Plex Meta Manager:** Used to create collections, overlays, playlists and much more!
- **Plex Auto Languages:** Used to auto update the language of your Plex Tv episodes
- **Recyclarr:** Used to sync the config of trash guides with your arr stack


## Dependencies

1. Linux
2. Docker / Docker Compose
3. OPTIONAL: Portainer - Docker GUI

## How to Use

1. Clone this repository / Copy the docker-compose.yml file:

   ```
   git clone https://github.com/DonMcD/ultimate-plex-stack.git
   ```
2. Rename the advanced-compose or basic-compose to docker-compose.yml
3. Fill in the required environment variables
5. Then enter the command ``` docker compose up -d ```
6. OPTIONAL: Publish a landing page (`site/`) and user-facing services through a Cloudflare Tunnel instead of opening router ports; put every admin host behind Cloudflare Access (Google). See `plans/setup/14-reverse-proxy-routing.md`.

## Example of Environment variables in Portainer
Keep in mind some variable names have changed since this screenshot was taken
<img width="657" alt="image" src="https://github.com/DonMcD/ultimate-plex-stack/assets/90471623/9a614eb0-8ff7-4eb9-b154-61c08cd595e9">

  
File location examples:
- {MEDIA_SHARE} = /share
- {BASE_PATH} = /home/username/docker

To allow hardlinking to work (which you will definitely want!) you will have to use the same root folder in all of your container path. In this example we use "/share", so in the container it will look like "/share/downloads/tv"

An example of my folder structure:  
![image](https://github.com/DonMcD/ultimate-plex-stack/assets/90471623/2003ac26-a929-4ff6-ad67-e35fc51fb51a)
  
- Feel free to expand your folders to also include "books" or "music" as you need for your setup
  

  
1. In Radarr you will want to set your category to "movies", this will create the movies folder
2. In Sonarr you will want to set your category to "tv", this will create the tv folder

  
Anytime you reference your media folder in a container you want the path to look like /share/media/tv instead of /tv like a lot of the default guides say, if you do end up mapping the path as /tv hardlinking will not work

## Agent skills: Orbital Media Station administration

Coding agents working in this repo should load
[`.agents/skills/station-admin/SKILL.md`](.agents/skills/station-admin/SKILL.md)
(or [`station-admin-bootstrap`](.agents/skills/station-admin-bootstrap/SKILL.md) when
bringing up a fresh host or migrating an existing instance to a new machine). Run
`make skills-install` (`.\scripts\install-skills.cmd` on Windows, `sh
scripts/install-skills.sh` on Linux/macOS) to link `.agents/skills/*` into
`~/.agents/skills/` via directory junctions / symlinks with zero copy drift.
`station-admin` is the parent/umbrella skill of a skills family and a short router
to the `docs/` source of truth (the [docs index](docs/README.md): architecture,
configuration, networking, maintenance, health watch-list, troubleshooting); it
holds no runbooks and no secrets. Its "Administration areas" subsections are the
natural split points for sibling/child skills (currently `station-admin-bootstrap` and `station-admin-site`;
future area splits `station-admin-stack`, `station-admin-networking`,
`station-admin-media-stack`, `station-admin-storage`, `station-admin-users`,
`station-admin-maintenance`) that live under
`.agents/skills/<name>/SKILL.md` and inherit the parent's shared conventions,
golden rules, and **documentation loop** instead of duplicating them. Any
admin skill keeps `docs/` current: behaviour changes update the affected
`docs/` page in the same commit or an adjacent commit of the same push (see the
skill's "Documentation loop" table). When a doc or skill is added, renamed, or
deleted, adjust the skill's pointer map too.

- **Syncing a private instance repo:** `make instance-sync` (`python scripts/sync-instance.py`) copies `.env.config` and `site/` from a sibling instance repo (e.g., `../cooper-station` or `INSTANCE_DIR`) into the gitignored runtime paths without touching `.env.secrets` or `config/site/station-log.json`.

## Possible Additions

1. Organizr - Creates a lovely dashboard to help navigate to all of your apps
2. Portainer - Docker GUI
3. UptimeKuma - Gives you the ability to monitor your services

