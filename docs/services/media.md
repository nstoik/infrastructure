# Media Services
This is the documentation for media services in my infrastructure.

## Hosts
- `docker-01.home.stechsolutions.ca`: This host runs docker containers for media services

## External Webpage and Access
The media services are accessible via the external webpage at [media.stechsolutions.ca](https://media.stechsolutions.ca). Access to the services is managed through Traefik reverse proxy with basic authentication. The username is 'user'. The password is stored in Bitwarden, and its hash is in the vault as `secret_traefik_homepage_media_password_hash`.

## Services
- `downloader`: This service runs qBittorrent with VPN for downloading torrents securely. [qbittorrentvpn docker](https://github.com/nstoik/docker-qBittorrentvpn) is a forked version of an older image. This version focuses on using WireGuard for VPN connectivity.
- `qbit_manage`: This service manages qBittorrent downloads, including automatic rechecking, categorization, and notifications. It uses [qbit_manage](https://github.com/StuffAnThings/qbit_manage) with a user-defined configuration.
- `prowlarr`: This service is an indexer manager for torrent and usenet indexers. It integrates with download clients to automate the search and download process.
    - indexers behind Cloudflare need the `flaresolverr` tag (see [Prowlarr](#prowlarr)).
- `flaresolverr`: This service provides automatic CAPTCHA solving for Prowlarr indexers using FlareSolverr. It exposes Prometheus metrics at `/flaresolverrmetrics` via Traefik.
- `profilarr`: This service manages profiles for media management applications like Radarr and Sonarr. It helps in organizing and maintaining consistent settings across multiple applications.
- `radarr`: This service manages movie downloads and organization. It integrates with download clients and indexers to automate the process of finding, downloading, and organizing movies.
- `sonarr`: This service manages TV show downloads and organization. It integrates with download clients and indexers to automate the process of finding, downloading, and organizing TV shows.
- `chaptarr`: This service manages audiobook and ebook downloads and organization. It is a Readarr fork (Readarr was retired in June 2025); see [Chaptarr](#chaptarr).
- `tautulli`: This service monitors Plex Media Server activity and provides detailed statistics and notifications about media consumption.
- `rewindarr`: [Rewindarr](https://github.com/RaunoT/rewindarr) shows Plex statistics from Tautulli and a yearly Spotify Wrapped style Rewind for each user. It's public at [rewind.stechsolutions.ca](https://rewind.stechsolutions.ca) (see [Rewindarr](#rewindarr)).
- `ombi`: This service provides a user-friendly interface for requesting media on Plex Media Server. It allows users to request movies and TV shows, which can then be approved and added to the server.
- `plex`: Plex Media Server hosting the media library (see Plex configuration below).
- `audiobookshelf`: Audiobook, ebook and podcast server. Listeners use the AudioBooth iOS app or the web player; remote listeners reach it over Tailscale, not the public internet.
- `tdarr`: This service is a media transcoding and management tool that helps optimize media files for better performance and compatibility.

## Configuration
Configuration for these services can be found in the respective `docker_compose` YAML files located in the host variable directories, such as:
- `inventories/home/host_vars/docker-01.home.stechsolutions.ca/docker_compose/downloader.yaml.j2`

### QBittorrent with VPN
On first setup, you need to get the auto generated password from the log file, and then change the webui password to the desired password (stored in Bitwarden).

### Qbit Manage
The configuration for qbit_manage is templated using Jinja2 and can be found [here](../../files/qbittorrentvpn/qbit_manage_config.yml.j2). Key configurations include:
- Commands to run (recheck, category update, tag update)
- Category definitions for organizing downloads
- Tracker tags for all in use trackers
- Notification settings using Apprise
- Retention policies for completed downloads (including specific settings for private trackers)

### Radarr
Radarr is configured via its web interface.
- Access the web UI and set the initial username and password (stored in Bitwarden).
    - You will need to change the `<AuthenticationMethod>Forms</AuthenticationMethod>` to `External` in the `config.xml` file in order to login to the web UI.
    - Change the password and set it back to `Forms` authentication method.
- Change Certification Country to "Canada" in Settings -> Metadata.
- Add Download Client (qBittorrent VPN).
    - Set Post-Import Category to "radarr-finished"
    - Uncheck "Remove Completed"
- Add notifications using Ntfy.
    - one general one for all grabs
    - one alert one for issues
- Add root movie folder `/movies`.

### Sonarr
Sonarr is configured via its web interface.
- Access the web UI and set the initial username and password (stored in Bitwarden).
    - You will need to change the `<AuthenticationMethod>Forms</AuthenticationMethod>` to `External` in the `config.xml` file in order to login to the web UI.
    - Change the password and set it back to `Forms` authentication method.
- Add Download Client (qBittorrent VPN).
    - Set Post-Import Category to "sonarr-finished"
    - Uncheck "Remove Completed"
- Add notifications using Ntfy.
    - one general one for all grabs
    - one alert one for issues
- Add root TV show folder `/tv`.

### Prowlarr
Prowlarr is configured via its web interface.
- Access the web UI and set the initial username and password (stored in Bitwarden).
- Add the FlareSolverr connection for automatic captcha solving: **Settings → Indexers → Add Indexer Proxy → FlareSolverr**.
    - Host: `http://flaresolverr:8191/` (FlareSolverr runs as a separate container on the shared `arr_network`).
    - Tags: create and assign a `flaresolverr` tag. The proxy only applies to indexers that share this tag.
- Add the Sync Profiles for private trackers.
- Add Download Clients (qBittorrent VPN).
- Add notifications using Apprise.
    - one general one for all grabs
    - one alert one for issues
- Add indexers
    - Tag any indexer behind Cloudflare with `flaresolverr`. To tag several at once, use **Select Mode → Set Tags** on the Indexers page.
- Add Applications
    - Radarr
    - Sonarr

#### Troubleshooting indexers
- **"Blocked by CloudFlare Protection" / "Cloudflare protection detected, Flaresolverr may be required"**: the site added a Cloudflare challenge (this can hit indexers that used to work). Add the `flaresolverr` tag.
- **"Empty cookies returned by FlareSolverr"**: FlareSolverr could not solve the site's challenge. Disable the indexer if a working alternative exists.
- **"Resource temporarily unavailable"** or **"Unable to connect to indexer ... DNS/SSL issues"**: a DNS lookup failed (the Alpine image fails if either the A or the AAAA query returns SERVFAIL). docker-01 resolves only through pihole-2, so check pihole-2.
- **Indexers stay disabled after the cause is fixed**: Prowlarr backs off failing indexers for up to days. Use **Test All Indexers** on the Indexers page to clear the backoff on every indexer that passes. **System → Status** lists indexers that are still unavailable.

### Chaptarr
Chaptarr's `config.xml` is seeded from a template on the first deploy, with the API key from `secret_chaptarr_api_key` (32 lowercase hex characters, eg. `openssl rand -hex 16`). Unlike Radarr's and Sonarr's it's `create_only`: Chaptarr rewrites the file itself, so later deploys leave it alone. To change the key afterwards, change it in Settings → General as well as in the vault. The rest is set in the web page: see [Chaptarr and Audiobookshelf setup](#chaptarr-and-audiobookshelf-setup).
- **Login:** the template's `Forms` setting shows a login page with no user yet. On a fresh install, on docker-01, change `<AuthenticationMethod>Forms</AuthenticationMethod>` to `External` in `~/docker_mounts/downloader/chaptarr/config.xml` and `docker restart chaptarr`. In Settings → General → Security, set Forms, Authentication Required Enabled and the username and password (the *arr login in Bitwarden), and save; Chaptarr writes `Forms` back. Chaptarr is open while it's `External`, so do this straight away.
- **Naming:** books go to `Author/Series/NN - Title {Narrator}/`, the layout Audiobookshelf reads (see [Folder names](#audiobookshelf)). Chaptarr drops empty parts, so a book without a series lands in `Author/Title {Narrator}/`. Renaming multi-file books is safe: Audiobookshelf takes chapter names from the files' tags, not their names.
    - Chaptarr's series data can be wrong for books with many editions. For The Wheel of Time it picked a Hebrew series and positions like `6, 6 pt. 1+2`. Always use Preview Rename before Rename on an author, and fix such folders by hand (then Rescan the author) rather than renaming.
- **Metadata profile:** "Audiobook Default" is limited to English, popularity 1000 and up, and skips parts, sets and books with no date. Without it an author brings in hundreds of translations, box sets and same-name authors' books. Books with files are never filtered out.
- **Download client:** qBittorrent through Traefik, like Radarr (`qbittorrent.home.stechsolutions.ca:443`, SSL, with the web UI login). The container name `qbittorrentvpn` fails qBittorrent's host header check, and through Traefik it answers 401 without the login.
- **Monitoring:** monitor books, not series or authors. A series in Chaptarr also holds prologues, short stories, split editions and companions, and monitoring it searches for all of them. Add authors with Monitor set to None, then turn on just the books wanted.
- **Narrators:** to choose a narration, use the 🎙 button in a book's Narrator column ("Search for narrator variants") and select the version. The "Selected Audiobook Narrators" custom format (score 50 in the Audiobook profile) then prefers releases by that narrator. A second narration of a book gets its own `{Narrator}` folder, so both stay in the library.
- **Series packs:** Chaptarr searches one book at a time, so a complete-series pack (eg. the Stephen Fry Harry Potter on TorrentLeech) never matches. Search and grab it in Prowlarr instead, then use Wanted → Manual Import on its folder under `/downloads/temp/prowlarr/`, assign each book's files, and import with **Hardlink/Copy** so a private tracker torrent keeps seeding.
- **Fixing a wrong match:** Manual Import hides files that already belong to a book. Delete the wrong book entry first (leave Delete Files unchecked; add an exclusion only if it's not another edition of a wanted book), then Manual Import the folder.
- Chaptarr is beta software: keep the image pinned, back up `/config` before upgrades, and read release notes for steps such as Refresh Files or Retry Match.

### Audiobookshelf
The `storage3/audiobooks` share (mounted at `/mnt/nfs/audiobooks`, 250 GB quota) holds three sibling library folders, created by the docker-01 deploy (`docker_mounts_subfolders`). Library folders must not sit inside one another, or a library scans the others' files too.

| Folder on the share | Library | Type |
| --- | --- | --- |
| `Audiobooks/` | Audiobooks | Book |
| `Ebooks/` | Ebooks | Book |
| `Podcasts/` | Podcasts | Podcast |

**Folder names:** Audiobookshelf reads `Author/Series/Title` (or `Author/Title`). It only takes a series number from a book folder named like `01 - Title`, `1. Title` or `Book 01 Title`; `01 Title` keeps the number in the title and loses the order. A trailing ` {Name}` is read as the narrator and left out of the title.

**Setup:**
- Create the root user on first visit (stored in Bitwarden).
- Create an API key under Settings → API Keys (never expires) and store it as `secret_audiobookshelf_api_key`. The homepage widget and Chaptarr's rescan connection both use it.
- Create the three libraries and Chaptarr's connection to Audiobookshelf: see [Chaptarr and Audiobookshelf setup](#chaptarr-and-audiobookshelf-setup).
- After a scan, use Match (or batch Quick Match) on Audible to fill in narrators and covers. Audible's series name can differ from the folder's (eg. "Stephen Fry's Greek Myths"), and a single book can come back with the wrong series. Check the Series view afterwards, or untick Series in Match to keep the folder's.
- Listener accounts: type **User**, not Admin. Allow downloads (for offline listening); leave delete and upload off. Give access to the libraries the listener should see.

**Listening:** the AudioBooth iOS app (free) signs in to `https://audiobookshelf.home.stechsolutions.ca` with the listener's own account, so progress and bookmarks are kept per user. AirPlay works from the iOS Control Center or lock screen.

**Remote access:** Audiobookshelf is not published through `docker-cloud-01`. Remote listeners join the tailnet instead (it had unauthenticated flaws in 2026, eg. CVE-2026-71209). For each listener:
- Invite them as a member in the Tailscale admin console.
- Add a grant for them to `10.10.5.24:443` (Traefik on docker-01) and port 53 on the Pi-holes (`10.10.1.11`, `10.10.5.11`), then back up the policy to [files/tailscale/](../../files/tailscale/).
- In the Tailscale iOS app, enable VPN On Demand: Wi-Fi "Except On" the home network, cellular "Always".

### Chaptarr and Audiobookshelf setup
Done by hand after the first docker-01 compose deploy, once Chaptarr's login (above) and the Audiobookshelf root user and API key exist. Secrets are in the vault and Bitwarden.

**Audiobookshelf** (Settings → Libraries; do this first, Chaptarr's connection test needs a library):
- [ ] **Audiobooks**: type Book, folder `/audiobooks/Audiobooks`, metadata provider Audible (`audible.ca`).
- [ ] **Ebooks**: type Book, folder `/audiobooks/Ebooks`, metadata provider Google Books.
- [ ] **Podcasts**: type Podcast, folder `/audiobooks/Podcasts`, metadata provider iTunes.

**Chaptarr:**
- [ ] Media Management: turn on Rename Books, and set Standard Book Format to `{Book Series}/{Book SeriesPosition:00} - {Book Title} {{Narrator}}/{Book Title}{ (PartNumber:smart)}`. Turn on adding missing authors from completed downloads.
- [ ] Profiles → Metadata: in "Audiobook Default", allowed languages `eng`, minimum popularity 1000, and tick skip missing release date, skip parts and sets, and skip omnibus editions with no identifier.
- [ ] Media Management → Root Folders:
  - `/audiobooks/Audiobooks`, named Audiobooks, type audiobook, quality profile Audiobook, metadata profile Audiobook Default.
  - `/audiobooks/Ebooks`, named Ebooks, type ebook, quality profile E-Book, metadata profile Ebook Default.
  - For both, set Monitor and Monitor New Items to None (choose books one by one; see [Chaptarr](#chaptarr)).
- [ ] Download Clients → qBittorrent, named Qbittorrent:
  - host `qbittorrent.home.stechsolutions.ca`, port 443, SSL on, username `nelson` and the qBittorrent web UI password
  - categories `chaptarr`, and post-import categories `chaptarr-finished`, for both audiobooks and ebooks
  - remove completed downloads off, remove failed downloads on
- [ ] Connect → ntfy, twice. Both use server `https://ntfy.stechsolutions.ca`, username `nelson` and the ntfy password, priority 3, and click URL `https://chaptarr.home.stechsolutions.ca/`.
  - **ntfy - Release Grabs**: topic `media`; on release import, upgrade, author added, book added, and book file delete for upgrade.
  - **ntfy - Alerts**: topic `media-health`; on health issue (include warnings), application update, and book file delete for upgrade.
- [ ] Connect → Audiobookshelf, named ABS: host `audiobookshelf`, port 13378, the Audiobookshelf API key; on release import, upgrade, rename, book file delete, and book file delete for upgrade.

**Prowlarr:**
- [ ] Settings → Apps → add a **Readarr** app (Prowlarr has no Chaptarr type), named Chaptarr: Prowlarr server `http://prowlarr:9696`, Readarr server `http://chaptarr:8789`, Chaptarr's API key (`secret_chaptarr_api_key`), sync level Full Sync, sync categories 3030 and 7000–7060.

Not covered here: listener accounts (above), and books (monitoring and narrator choices; see [Chaptarr](#chaptarr)).

### Profilarr
Profilarr is configured via its web interface.
- On first run, navigate to the web UI — it redirects to `/auth/setup` to create the admin account. Store credentials in Bitwarden.
- Link the Dictionarry database: **Settings → Databases → Add Database**.
- Add arr instances: **Settings → Arr Instances** → add Radarr and Sonarr with their API keys.
- Confirm Media Management settings are correct (naming, folders, etc).
- Select the desired profiles to sync — start with the default 1080p Efficient profile.
- Configure ntfy notifications: **Settings → Notifications → Add** → select ntfy, set topic to `media-health`, enable for failures only.

### Tautulli
Tautulli is configured via its web interface.
- Best case scenario, copy an existing Tautulli database from another installation to preserve all settings and history.
- The API key is stored in the Vault and is used in the homepage widget configuration.
- Set the Plex server connection if required.
- Configure notifications using Ntfy. You need to get the ntfy Access Token from the ntfy web UI.
    - one general one for all notifications
    - one alert one for issues

### Rewindarr
Users sign in with their Plex account; only users of the Plex server get in, and the server owner and Plex admins are Rewindarr admins.

- **Addresses:** `https://rewindarr.home.stechsolutions.ca` on the home network and Tailscale, and `https://rewind.stechsolutions.ca` publicly. The public route is in `files/traefik/dynamic/media_homepage.yaml` on docker-cloud-01 and reaches docker-01 over Tailscale. `NEXT_PUBLIC_SITE_URL` is left unset, so Rewindarr answers on whichever address was used (from `X-Forwarded-Host`, which docker-01's Traefik trusts from the vpn host).
- **First start:** the deploy writes `settings.json` from `files/rewindarr/settings.json.j2` with the Tautulli and Plex connection (API key and token from the vault) and the server name. It's `create_only`, so it's only written when missing: after that Rewindarr owns the file, and settings are changed in its web page. On a new install, open Rewindarr straight away and finish its setup, because the settings pages are open without signing in until every page has been saved once.
- **Email (Mailgun):** Rewindarr can email each user their Rewind and an optional newsletter. It sends through Mailgun's SMTP (`smtp_host`:`smtp_port`, STARTTLS) as `rewindarr@mg.stechsolutions.ca`, with the password in the vault as `secret_rewindarr_mg_password`, from `default_user_email`, with links to `https://rewind.stechsolutions.ca`. The seed writes these on a new install; on an existing one, enter them under Settings → Email. Users' addresses, the newsletter and the Rewind release email are chosen there too.
- **Settings chosen:** the seed also holds the choices made in the web page (see the template). In short: every page needs a sign-in, users see only their own History and Activity, and Rewind invites are emailed on the release day (Dec 1); the newsletter is off. A change made later in the web page isn't copied back, so update the template too if a rebuild should keep it.
- **Data:** `docker_mounts/media/rewindarr` holds `settings.json`, the login secret (`auth-secret`, created by Rewindarr) and the play history cache (`play-history.json.gz`). Losing the folder signs everyone out and rebuilds the cache from Tautulli.
- **Library sizes:** the storage story needs Tautulli's **Calculate Total File Sizes** (Settings → General, under Show Advanced) and a **Refresh media info** on each library in Tautulli. The first refresh of a large library is slow.
- **Jellyfin:** combining Plex and Jellyfin needs Tracearr as the statistics source instead of Tautulli; see #251.

### Ombi
Ombi is configured via its web interface.
- Best case scenario, copy an existing Ombi database from another installation to preserve all settings and requests.
- Log in is via Plex OAuth, so no separate username/password is required.
- Under Settings -> Configuration -> General
    - Ensure the base URL is set to `/ombi` to work with the external Traefik reverse proxy.
    - Set the API Key to the value stored in the Vault.
- Under Settings -> Configuration -> Customization
    - Set the Application URL to `https://media.stechsolutions.ca/ombi` to work with the external Traefik reverse proxy.
- Under Settings -> Configuration -> Issues
    - Enable issues
- Under Settings -> Configuration -> Users
    - Configure user roles and permissions as desired. Enable import from Plex and Plex Admin.
- Under Settings -> Configuration -> Authentication
    - Ensure Plex is set up as the authentication provider.
- Under Settings -> Media Servers
    - Ensure the Plex Media Server connection is set up.
    - Enable User Watchlist Requests
- Under Settings -> TV Shows
    - Configure Sonarr connection with API key.
- Under Settings -> Movies
    - Configure Radarr connection with API key.
- Under Settings -> Notifications -> Email
    - Configure email notifications as desired.
    - Currently using SMTP with Gmail SMTP server to personal email account.(TODO: Migrate to Mailgun or similar service)
- Under Settings -> Notifications -> Newsletter
    - Configure newsletter settings as desired.
- Keep using Discord for request notifications until Ombi supports Ntfy.

### Plex
- Docker: expose port `32400` (eg. `-p 32400:32400/tcp`).
- Router: forward TCP `32400` (or chosen external port) -> `<PLEX_HOST_IP>:32400`.
  - Only works when the home network has a real public IP. If it's behind CGNAT (eg. Starlink), see [Plex Direct Connect Relay](./cloud_hosts.md#plex-direct-connect-relay-temporary-cgnat-workaround) for the VPS-forwarding workaround.
- Claim: set `PLEX_CLAIM` env var for first-boot server claim if needed.
- Plex UI: Settings → Server → Remote Access — enable manual port if not auto, enter external port, then retry until green.
- Integrations: configure Tautulli and Ombi to point to the Plex server and use API keys stored in the Vault.
- Enable GPU transcoding in Plex settings if using GPU passthrough in Docker.
- Set up media libraries and organize media files in the `/movies` and `/tv` directories as configured in Radarr and Sonarr.
- Set the LAN network in Plex settings so devices on the local network can connect without internet access.

### Tdarr
The docker container is configured to be deployed via Ansible. However, the Tdarr server needs to be configured manually after the container is running.
- Navigate to the [web interface](https://tdarr.home.stechsolutions.ca)
- Set up the libraries for the media files (mounted as /movies and /tv in the container).
- Set the Transcode cache for each library to be /temp (mounted as /temp in the container).
- Set up the Flow transcode plugin. Current flow logic is as follows:
    - If the video is AV1, or 480p, or 576p, or Other, then ensure the audio stream has 2 channel AAC, remove data streams, and reorder data streams.
    - Otherwise, do the same checks but also set 10 bit video, set MKV as the container format, set the FFMPEG settings to HEVC, medium preset, quality 27, hardware encoding, and force encoding.
    - Set the custom FFMpeg command to use 7 threads
    - Then run the FFMpeg command
    - Then compare the file size and file duration to the original file to make sure it didn't change too drastically.
    - Then replace the original file.
    - Then notify either Radarr or Sonarr that the file has been replaced.
- Set the Cache Threshold to 25GB
- Set the job history size limit to 3 GB

A second Tdarr node is configured with the same settings but is used as a worker node to offload the transcoding work from the main server. The second node is configured to connect to the main server and will automatically receive jobs when they are created. The second node uses a GPU for transcoding. It starts as paused so the node will only be used when manually unpaused for large transcoding tasks.