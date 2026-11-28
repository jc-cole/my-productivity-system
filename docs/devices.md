# Device sync

Use HTTPS URLs from your Tailscale or VPS setup. On private Tailscale endpoints, the device must be connected to your tailnet and the host must remain awake. CalDAV credentials are `CALENDAR_USER` / `CALENDAR_PASSWORD` from `.env`. These are distinct from the dashboard and Vikunja logins. Use the root Radicale endpoint for discovery, or explicit collections such as `https://calendar.example.com/progress/personal/` and `/progress/work-sessions/`.

## iPhone

Settings → Apps → Calendar → Calendar Accounts → Add Account → Other → Add CalDAV Account (older iOS versions place Calendar directly in Settings). Enter server hostname, Radicale username/password, and a useful description. In Advanced, verify SSL and port (443 for a VPS, e.g. 9443 for the private Serve example); set the account URL to the full HTTPS root/owner URL if discovery needs it. Select Personal and Work Sessions in the Calendar app. Do not put a browser-login gateway in front of CalDAV. Exact labels depend on iOS version.

Test on your physical phone: create a disposable event in Personal, refresh the dashboard, move it on the phone, refresh again, then delete it and verify disappearance. Schedule a disposable task from the dashboard and check the Work Sessions calendar. Move that ordinary session on the phone and confirm its updated time in the dashboard. Review the displayed timezone, DST boundary dates, and all-day behavior. Never use valuable events for an initial sync test.

## Linux

Thunderbird: Calendar → New Calendar → On the Network; enter username and the HTTPS Radicale URL, allow discovery, choose collections, and store credentials in Thunderbird’s credential manager if desired. Evolution: New → Calendar → CalDAV, then supply HTTPS collection URL and username and discover calendars. GNOME Calendar: add a calendar from a network/online account URL if your installed version offers CalDAV; some versions rely on Evolution Data Server setup through Evolution/Online Accounts. Thunderbird/Evolution are the more direct fallback when GNOME’s account UI differs.

Test create/move/delete using the same disposable round trip as above. Calendar clients may poll; use manual refresh when checking. The source Radicale service stores events, while the client renders them and supplies local reminders/notifications from event alarms. Work Sessions created here have no default alarm. Configure alarms in your client if wanted. No instantaneous push delivery or reliable unattended notifications are promised; test with the phone locked and laptop asleep before depending on reminders.

## Vikunja on laptop and phone

Open the configured Vikunja HTTPS URL, sign in with its separate password, and optionally install/add to Home Screen using your browser’s PWA support. This provides full project management without adding another task database. Confirm a disposable task created there appears after dashboard refresh, then complete it in either interface. The custom dashboard itself is a responsive web page and has no offline write/cache implementation.

## Optional Reminders / VTODO

Vikunja’s [CalDAV documentation](https://vikunja.io/help/caldav/) still labels task CalDAV early alpha and client compatibility variable. It uses **VTODO tasks**, not Radicale’s **VEVENT calendar events**. In pinned Vikunja, inspect Settings → CalDAV for your URL/authentication details and exact supported fields. If testing iPhone Reminders, add a **separate Vikunja** CalDAV account using those details, and test create/complete/due-date behavior with a disposable project. Do not make this the only task interface, assume every Reminders field maps, or expect scheduled Work Sessions to become Reminders. This path has not been tested on a physical iPhone; the core system uses Vikunja’s supported REST API/web UI instead.

## Android

A CalDAV account/sync client such as DAVx⁵ plus an Android calendar UI can use the same Radicale HTTPS endpoint. Discover Personal/Work Sessions, enable sync, select those calendars in the UI, then test the round trip and notification behavior under Android battery restrictions. Task access remains Vikunja’s web app. No server redesign or Apple/Google account is required. Installing/testing specific apps on your devices remains a manual step; none were installed here.
