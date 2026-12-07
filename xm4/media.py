# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pause and resume whatever is playing, through Windows media controls.

Needs the optional `winrt-Windows.Media.Control` package.
"""


class Media:
    def __init__(self):
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus)
        self._manager = GlobalSystemMediaTransportControlsSessionManager
        self._playing = GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING

    async def _sessions(self):
        return (await self._manager.request_async()).get_sessions()

    async def pause(self):
        """Pause everything that is playing. Return the apps that were paused."""
        paused = []
        for session in await self._sessions():
            if session.get_playback_info().playback_status == self._playing:
                if await session.try_pause_async():
                    paused.append(session.source_app_user_model_id)
        return paused

    async def play(self, apps):
        for session in await self._sessions():
            if session.source_app_user_model_id in apps:
                await session.try_play_async()
