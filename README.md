# The Studio

**Make a good video of yourself talking, with a cheap camera and microphone.** The Studio is a free Windows app for one person and one
computer. You write the script, read it from a teleprompter while you record, and the Studio makes a first edit: it shortens long
pauses, takes out lines you broke off and began again, frames your face, evens out the sound, adds captions and checks the result.
You can then change it by its words. It works with or without an AI.

## [Download the Studio for Windows](https://github.com/JScottCarter/the-studio/releases/latest)

1. Download `Studio-<version>.zip`.
2. **Extract All first.** Right-click the zip and choose **Extract All**. It can take several minutes. The Studio does not open
   from inside the zip.
3. In the new folder, double-click **Open the Studio**. The first start can take a few minutes on a slow computer.
4. Press **Get the parts**. The Studio then downloads the free programs it works with, once. You can write your script meanwhile.
   Recording and making a video need the parts.

It needs no administrator rights. To remove it, delete the folder, and also `%LOCALAPPDATA%\Studio` (the parts, several GB) and
`%APPDATA%\Studio` (your settings). Your projects are in `Documents\Studio`, unless you chose another folder. If
Windows keeps Documents in OneDrive, your recordings are copied to OneDrive too: you can choose another folder in Settings.

The Studio does not look for updates. To update, close it, download the new zip, extract it to a new folder and delete the old one.
Your projects, settings and parts are kept outside that folder.

## What you need

- Windows 11 on an Intel or AMD processor. Windows 10 has not been tried. A graphics card from NVIDIA makes some steps faster, but
  is not needed.
- A webcam and a microphone, or a video you already have.
- For the parts: a download of about 4 GB, or about 7 GB on a computer with an NVIDIA card. Have 7 GB free, or 14 GB with an
  NVIDIA card, and more for the Studio itself and your videos. It does not start the download when there is too little room.
- An internet connection for the parts. After that you need one only for an AI, for picture and music searches and for posting.
- Patience on a slow computer: on our slowest test machine, a clip of half a minute took about 20 minutes to become a video.

There is no Mac download. The code is written to run on a Mac with Apple Silicon [from source](docs/DEVELOPING.md), with
limits, but nobody has tried the whole of it there.

## From script to finished video

Choose **New video** in **My videos** and give it a name. The steps are on the left. You can open them in any order.

| Step | What you do there |
|---|---|
| Script | write or paste what you want to say, or open a text, Markdown, Word or OpenDocument file |
| Record | check your light and microphone, then read from the teleprompter while the camera runs, or bring in a video |
| Edit | pick a take and press **Make the video**, wide, tall or both, then change it and export it |
| Review | go through what the Studio's own check found, or ask an AI you choose for notes |
| Publish | find the finished file, and the steps for posting it on YouTube, TikTok and Instagram |
| Podcast | make one sound file (MP3) from your recordings, with chapters, show notes and music if you want them |

### When you record

- **The words follow your voice** when you choose **Voice (local)**. They can also move at a steady pace or by hand. The strip with
  the words can float under your camera.
- **Check my light** names one thing to change at a time, such as a window behind you or a face that is too dark.
- **Sound check** records you on every microphone you tick, says which one sounds best and keeps the settings that suit your voice.
  It takes about two minutes. **Check microphone** is a shorter test.
- **Second camera** is optional. You choose which lines it shows, before or after the take. Test both cameras first: not every computer
  can record two.

### When you edit

- **Cuts and captions** shows the words of a finished video. Click words to cut them, hear the cut first, read a line again, or
  correct a caption. Each change makes a new version. The old one stays.
- **Preview look** shows a picture style on your recording before you make the video. There are 13 styles, with sliders for color, light and
  background blur. The first setting is no style.
- **Pictures** puts still pictures over your talk: your own, or from Wikimedia Commons, the Library of Congress and NASA. It uses only
  pictures with a licence on its list, and writes the credits for you.
- **Music** plays tracks from a folder of yours under your voice. It can also find free music by Kevin MacLeod
  (incompetech.com) for you, fetches a track only when you play or use it, and writes the credit for you.
- **Send to another editor** writes a timeline for DaVinci Resolve, Premiere, Final Cut Pro, Kdenlive or Shotcut. None of
  these files has been opened in its own program yet, so look the timeline over there before you rely on it.

## Your videos stay with you

- The Studio works on your computer. It does not post or upload your videos.
- **No AI is the usual setting.** If you choose one, a review can send it the captions, measurements, places where your words differ
  from the script, and still pictures from the video. Asking it for picture or music ideas sends the captions, and for music also the
  names, moods and lengths of your tracks. The video and its sound are never sent. The Studio asks each time and shows what it will send.
- A picture search sends your search words and the Studio's web address to the libraries you ticked, also without an AI. The Studio shows the words and asks first.
- A key is never in a file the app writes. The app never deletes a recording you kept or a finished video. Old versions stay on the disk, so a
  project grows.

## Good to know

- It understands English speech only.
- It is made for one person talking to a camera. It is not a general video editor.
- It measures the sound but cannot judge it as you do. Watch and listen to the whole video before you post it.
- It cannot repair everything. A very dark room or a head outside the picture stays that way.
- Voice clean-up works on recordings made in the Studio. It is not used on a video you bring in.
- Four of the parts are extras: two for noise and echo, one for background blur and one for following your voice faster. **Get the parts**
  fetches them too, about 0.3 GB of the total. A video can be made without them.
- For an AI you can use Claude Code or Codex, if you already have one and are signed in, or a model that runs on your own computer. Paying with a
  key is switched off.
- Claude Code and Codex are other companies' programs, used with your own account and under their terms. Neither company made or
  endorses the Studio.
- Windows can still block a file on some computers. Do not turn the protection off: [tell us](https://github.com/JScottCarter/the-studio/issues).
  The app's log helps us: **Settings**, then **Help**, then **Show log**. Read it before you share it, because it can hold file names.
- The parts come straight from their makers, under their own licences. PyTorch for Windows holds software from Intel, and from NVIDIA
  on a computer with an NVIDIA card, that is not free software: [NVIDIA's terms](https://docs.nvidia.com/cuda/eula/index.html),
  [Intel's packages](https://pypi.org/project/mkl-static/).

## Licence

GPL-3.0-or-later, with an additional permission: see [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md), which lists every part made by others.
The videos you make are yours. To work on the code, read [docs/DEVELOPING.md](docs/DEVELOPING.md).
