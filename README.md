# Voice Comms for VerseMFD

See Discord audio activity on a tablet or second display. Keep your game in focus and let [SC Radio](https://github.com/Fowlplaychiken/SC-Radio-Wingman) make room for the conversation.

![Example panel with Discord audio and a separate preview of the optional call view](docs/voice-comms.svg)

**[Get the panel](https://mfd.verseguide.com/#/marketplace/modules?open=voice-comms-4x81p)** · **[Download the Windows companion](https://github.com/Fowlplaychiken/VerseMFD-Discord-Voice/releases/latest/download/Voice-Comms-Windows-x64.zip)** · [How it works](docs/audio-activity.md)

## Set up on Windows

1. Add [Voice Comms](https://mfd.verseguide.com/#/marketplace/modules?open=voice-comms-4x81p) to [VerseMFD](https://mfd.verseguide.com/). Review and allow the local companion connection and panel updates. Already using the [GitHub panel](https://github.com/Fowlplaychiken/VerseMFD-Discord-Voice/releases)? Keep that copy.
2. Add the **Voice Comms** panel to a page. Use a square tile beside your crew controls or start with a [Crew Deck layout](https://github.com/Fowlplaychiken/SC-VerseMFD-Wingman-Module/blob/NewRepo/layout/crew-deck.md).
3. Extract **Voice-Comms-Windows-x64.zip** on the same PC. Open **START HERE.html** for the illustrated offline guide or **Start VerseMFD and Voice Comms.cmd** to launch both together. Keep the files in one folder.
4. Play sound through the Windows [Discord desktop app](https://discord.com/download). The meter reacts to app sound, including notifications. **Waiting for Discord audio** is normal before Windows opens a playback session.

Already have VerseMFD open? **Start Voice Comms.cmd** connects to it directly. Choose **Stop Voice Comms.cmd** to leave VerseMFD running, or quit VerseMFD to close both. The meter works without Wingman, a game, a microphone or a Discord login.

## Make room for voices

In [SC Radio](https://github.com/Fowlplaychiken/SC-Radio-Wingman/blob/NewRepo/docs/usage.md#use-a-tablet), turn on **Let the Discord voice panel lower music**. On the tablet choose **Lower** for a quarter of your radio level, **Silence** for zero or **Off** to leave it alone. The selection starts at **Off** each session. Your music fades back to your latest setting when activity stops. The game and Windows volume stay unchanged.

## Who’s speaking?

For names on your game screen, use [Discord’s own overlay](docs/discord-access.md#names-on-your-game-screen) with **Only While Speaking**. Keep Voice Comms on the tablet for the meter and radio controls. The overlay doesn’t share names with the tablet.

Speaker names on the tablet, self-mute and deafen require an [approved Discord application and consent](docs/discord-access.md). The download starts in audio mode. Call view is read-only unless you explicitly opt in to controls. It cannot identify people from sound. Discord restricts access to its [voice permissions](https://docs.discord.com/developers/topics/oauth2#oauth2-scopes). Treat call controls as a preview until verified with an approved app.

The companion reads audio levels without recording sound. An authorized call view can show names to **anyone who can see your MFD**. Use trusted displays. Only a temporary volume signal reaches SC Radio. No game inputs are sent.

[Portable setup and build](docs/packaging.md) · [Report a problem](https://github.com/Fowlplaychiken/VerseMFD-Discord-Voice/issues) · [Licenses](NOTICE.md)
