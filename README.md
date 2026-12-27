# Voice Comms for VerseMFD

See Discord audio activity on a tablet or second display. Keep your game in focus and let [SC Radio](https://github.com/Fowlplaychiken/SC-Radio-Wingman) make room for the conversation.

![Example panel with Discord audio and a separate preview of the optional call view](docs/voice-comms.svg)

**[Download the panel and Windows companion](https://github.com/Fowlplaychiken/VerseMFD-Discord-Voice/releases/latest/download/Voice-Comms-Windows-x64.zip)** · [How it works](docs/audio-activity.md)

## Set up on Windows

1. On the PC running [VerseMFD](https://mfd.verseguide.com/), choose **Extract All** on the ZIP. Open **START HERE.html** for an illustrated offline guide.
2. In VerseMFD, choose **Add-ons → Add from a file** and select **Voice Comms.vmfd** in the extracted folder. **Already have the panel?** Keep your existing [Marketplace](https://mfd.verseguide.com/#/marketplace/modules?open=voice-comms-4x81p) or local copy and skip the import.
3. Under **Add-ons → Modules**, review and start Voice Comms. Put the panel on a page, then open **Start VerseMFD and Voice Comms.cmd** in the extracted folder. Keep the files together.
4. Play sound through the Windows [Discord desktop app](https://discord.com/download). The meter reacts to app sound, including notifications. **Waiting for Discord audio** is normal before Windows opens a playback session.

Already have VerseMFD open? **Start Voice Comms.cmd** connects to it directly. Choose **Stop Voice Comms.cmd** to leave VerseMFD running, or quit VerseMFD to close both. The meter works without Wingman, a game, a microphone or a Discord login.

## Make room for voices

In [SC Radio](https://github.com/Fowlplaychiken/SC-Radio-Wingman/blob/NewRepo/docs/usage.md#use-a-tablet), turn on **Let the Discord voice panel lower music**. On the tablet choose **Lower** for a quarter of your radio level, **Silence** for zero or **Off** to leave it alone. The selection starts at **Off** each session. Your music fades back to your latest setting when activity stops. The game and Windows volume stay unchanged.

## Who’s speaking?

For names on your game screen, use [Discord’s own overlay](docs/discord-access.md#names-on-your-game-screen) with **Only While Speaking**. Keep Voice Comms on the tablet for the meter and radio controls. The overlay doesn’t share names with the tablet.

Speaker names on the tablet, self-mute and deafen require an [approved Discord application and consent](docs/discord-access.md). The download starts in audio mode. Call view is read-only unless you explicitly opt in to controls. It cannot identify people from sound. Discord restricts access to its [voice permissions](https://docs.discord.com/developers/topics/oauth2#oauth2-scopes). Treat call controls as a preview until verified with an approved app.

The companion reads audio levels without recording sound. An authorized call view can show names to **anyone who can see your MFD**. Use trusted displays. Only a temporary volume signal reaches SC Radio. No game inputs are sent.

[Portable setup and build](docs/packaging.md) · [Report a problem](https://github.com/Fowlplaychiken/VerseMFD-Discord-Voice/issues) · [Licenses](NOTICE.md)
