"""How to post a finished video by hand: plain data for the Publish room. SPDX-License-Identifier: GPL-3.0-or-later

The Studio uploads nothing and signs in nowhere (the owner's decision, Dec 24, 2026). It names the file and the steps.

Where the steps come from, read on READ_ON (check them again before a release; the sites change):
  YouTube     support.google.com/youtube/answer/57407 (upload), /2734796 (captions), /71673 (15 minutes), /15424877 (Shorts)
  TikTok      tiktok.com/support/faq_detail?id=7581826684085606968, "Web browser". Only its first three steps could be read,
              so the step after them names no button
  Instagram   facebook.com/help/456185931138729 (instagram.com on a computer)
Nobody has yet followed them with a real account.
"""
from dataclasses import dataclass

READ_ON = "December 24, 2026"


@dataclass(frozen=True)
class Place:
    key: str
    name: str
    site: str                     # the page that opens; the person signs in there
    help: str                     # the site's own instructions
    steps: tuple
    note: str = ""


_YOUTUBE = ("https://studio.youtube.com/", "https://support.google.com/youtube/answer/57407")
_YOUTUBE_STEPS = (
    "Open YouTube Studio and sign in.",
    "Choose Create at the top right, then Upload videos.",
    "Select the video file named above.",
    "Fill in the title and description, and say whether the video is made for kids. YouTube requires that answer.",
)
_PUBLISH = "Under Visibility, choose Private, Unlisted or Public, then save. Private lets you watch it there first."

YOUTUBE = Place("youtube", "YouTube", *_YOUTUBE, _YOUTUBE_STEPS + (_PUBLISH,),
                "A video longer than 15 minutes needs a verified YouTube account.")
SHORTS = Place("shorts", "YouTube Shorts", *_YOUTUBE, _YOUTUBE_STEPS + (_PUBLISH,),
               "YouTube makes a tall video a Short by itself when it is three minutes long or less.")
TIKTOK = Place("tiktok", "TikTok", "https://www.tiktok.com/", "https://www.tiktok.com/support/faq_detail?id=7581826684085606968", (
    "Open TikTok and sign in.",
    "Choose Upload at the top.",
    "Choose Select video to upload, or Select file, and pick the video file named above.",
    "Write a description, check who can see the video, then post it."),
    "In a browser the whole video is uploaded. To shorten it, use the TikTok app.")
REELS = Place("reels", "Instagram Reels", "https://www.instagram.com/", "https://www.facebook.com/help/456185931138729", (
    "Open Instagram and sign in.",
    "Choose Create on the left, then Post.",
    "Choose Select from computer and pick the video file named above.",
    "Choose Next, and pick a cover picture if you like.",
    "Choose Next again, write a caption, then choose Share."),
    "Instagram does not recommend reels longer than 3 minutes to new people, and says that not every account can make reels.")

PLACES = {"16x9": (YOUTUBE,), "9x16": (SHORTS, TIKTOK, REELS)}


def caption_step(mode, srt=""):
    """What to do about captions on YouTube, or "" when there is nothing to do. `srt` is the caption file's name, if there."""
    if mode == "separate" and srt:
        return ("For captions, open Subtitles on the left of YouTube Studio and select the video. Choose Add language, then Add, "
                "Upload file, With timing. Select %s, which is in the same folder, then save." % srt)
    if mode == "embedded":
        return ("These captions are inside the video file. YouTube's instructions ask for a separate caption file, so to add captions "
                "there, export again in Edit with a separate SRT.")
    return ""


def steps(place, mode, srt=""):
    more = caption_step(mode, srt) if place is YOUTUBE else ""
    return place.steps + ((more,) if more else ())
