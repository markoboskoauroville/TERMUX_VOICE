# Momentary updates

## 15.11.2026

Marko, by voice, word for word:

"Claude session is live on Nothing Phone now and use it to install Daemon with Termux. As soon as I start Termux, voice daemon should be there. So as if Termux is running, then you can talk with me. Let's set it up with the help of local Claude Code. and the same apply to Pixel phone"

Correction, same day, word for word:

"So if it's not already happening, it should start happening. You are not sending audio from Mac to the phones when you want to talk. You are sending text, and local daemon is talking."

Meaning: the Mac sends TEXT only (POST /say); the phone renders and plays the speech itself.

Marko, same day, word for word:

"This works. Now add Speechify key to the whole Protesys proces"

Meaning: English on both phones is spoken by Speechify, like langsay on the Mac (keys delivered to the phones without anyone typing them).

## 15.11.2026, relayed by the Nothing session (Marko's condensed words)

1. "Research on F-Droid all the Termux plugins and extensions, and pick the one that starts daemons when the phone boots, with the small Termux icon in the status bar showing it is running. Install it on both the Pixel and the Nothing Phone, and install the Voice Engine through it."
2. "The Voice Engine on the phones must look the same as on the Mac" (everything stays synchronized).
3. "He can't tell who is speaking, the Nothing Phone, the Mac or the Pixel. He wants one status window at the top, as on the Mac, saying who is speaking now and where the voice comes from, on every device."

Marko, 15.11.2026, word for word (relayed):

"what happened now, I was getting two messages at the same time, voice messages and [the phone] was reading two messages at the same time."

Meaning: one voice queue per device, never two voices at once; every speaker on a phone goes through voiced.

## 15.11.2026, Marko by voice, word for word (shades)

"This [voice daemon] is working nice. I also have this, uh, I don't know, I call it shade in the shade. I have nice status. I can see who is talking to me, but I'm missing the speed control. How can I control the speed of the talk? Uh, I think you need to open two shades, uh, or blinders. Let's call it shades, two shaders. One is showing who is sending the message and what is it in the message, and also as the text is spoken, it change the message. And I know in this shaders there are, there are limited numbers of action buttons. Open another shade for missing action buttons. Another shade can be controller shade, and I can do speed change, and anything else what fits to control the voice. Basically, I need pause, stop, restart, speed. Yes. So, if all those cannot fit in one shade, you make two shades. Please, update my voice engines on both phones. ... this is a better system on the phones not to have subtitles in the middle of the screen. Everything happens up there in the shade."

(His "shade" = an Android notification in the notification shade.)

## 15.11.2026, Marko's feedback after looking at the Nothing's shade, word for word (relayed)

"Please don't make two shades grouped. Make somehow two different processes so the Andre[Android] doesn't group them. And look at this screenshot, please. Voice engine waiting for the voice. Is that some old message? If it's not old, it's new. I don't want to see this. I want to see only voice engine while you speak. In meantime, it's hidden."

Marko, 15.11.2026, word for word (relayed, change of plan):

"If I understand correctly, right now I have two voice engines per phone, one new and one old one. This shade I sent you, which I was confused with, if that's the part of another voice engine, I definitely don't need two voice engines. I only need the latest one."

Meaning: the old Voice Engine Android app (community.auroville.voiceengine, :8720) is retired; TERMUX_VOICE (voiced :8840) is the only voice engine on the phones.

Marko, 15.11.2026, word for word (relayed, standing design rule):

"So basically we are quitting this thing which is putting pop ups with the subtitles. We have new shade style. We keeping the shade style."

Rule: on the phones no subtitle pop-ups or overlays anywhere, ever; voice status only in the notification shade, and only while speaking.

- 25.12.2026 about 17:25, Marko: "Please update the voice engine on my Pixel phone and any other phone. It needs to send media key when it speaks. It needs to pause my media. I am listening to Tidal and when you speak, you are together, so I cannot hear you at all. Nothing. I want you to press pause, you talk, and then you press play after you finish talk."
