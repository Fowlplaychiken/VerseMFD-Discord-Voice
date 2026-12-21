# Voice Comms for VerseMFD

See Discord audio activity on a tablet or second display. Keep your game in focus and let [SC Radio](https://github.com/Fowlplaychiken/SC-Radio-Wingman) make room for the conversation.

![Example panel with Discord audio and a separate preview of the optional call view](docs/voice-comms.svg)

**[Download both files](https://github.com/Fowlplaychiken/VerseMFD-Discord-Voice/releases)** · [Get VerseMFD](https://mfd.verseguide.com/) · [How audio detection works](docs/audio-activity.md)

## Set up on Windows

1. In [VerseMFD](https://mfd.verseguide.com/), open **Add-ons → Add from a file** and select the `.vmfd` file. Use only one copy of the add-on. Review **Voice Comms** and allow the local companion connection and panel updates.
2. Add the **Voice Comms** panel to any MFD page. A roughly square tile works well beside crew or radio controls.
3. Extract **Voice-Comms-Windows-x64.zip** on the same PC. Open **Start VerseMFD and Voice Comms.cmd** to launch both together. Keep the extracted files in one folder.
4. Play sound through the Windows [Discord desktop app](https://discord.com/download). The meter reacts to app sound, including notifications. **Waiting for Discord audio** is normal before Windows opens a playback session.

Already have VerseMFD open? **Start Voice Comms.cmd** connects to it directly. Choose **Stop Voice Comms.cmd** to leave VerseMFD running, or quit VerseMFD to close both. The meter works without Wingman, a game, a microphone or a Discord login.

## Make room for voices

In [SC Radio](https://github.com/Fowlplaychiken/SC-Radio-Wingman/blob/NewRepo/docs/usage.md#use-a-tablet), turn on **Let the Discord voice panel lower music**. On the tablet choose **Lower** for a quarter of your radio level, **Silence** for zero or **Off** to leave it alone. The selection starts at **Off** each session. Your music fades back to your latest setting when activity stops. The game and Windows volume stay unchanged.

## Optional call view

Speaker names, self-mute and deafen require an [approved Discord application and consent](docs/discord-access.md). The download starts in audio mode. Call view is read-only unless you explicitly opt in to controls. It cannot identify people from sound. Discord restricts access to its [voice permissions](https://docs.discord.com/developers/topics/oauth2#oauth2-scopes). Treat call controls as a preview until verified with an approved app.

The companion reads audio levels without recording sound. An authorized call view can show names to **anyone who can see your MFD**. Use trusted displays. Only a temporary volume signal reaches SC Radio. No game inputs are sent.

[Portable setup and build](docs/packaging.md) · [Report a problem](https://github.com/Fowlplaychiken/VerseMFD-Discord-Voice/issues) · [Licenses](NOTICE.md)
