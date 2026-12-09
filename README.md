# Proxena

Moiraine is an animated droid companion for ChatGPT in Firefox. Pick an idle expression in the extension menu: Neutral, Happy, Thoughtful, Sad, Playful, or Concerned. Each has three variations. She takes out a notepad while a response is pending and moves her mouth while a response streams.

## Try it in Firefox

1. Download the [Proxena Firefox add-on ZIP](https://github.com/ChorusReef/Proxena/raw/refs/heads/main/downloads/Proxena-Firefox-0.1.20.zip). Keep it zipped.
2. In Firefox, open `about:debugging#/runtime/this-firefox` and choose **Load Temporary Add-on**.
3. Select the downloaded ZIP. Open or reload ChatGPT to see Moiraine.

Open **Proxena** from Firefox’s extensions menu to change Moiraine’s expression, size, visibility, or side. She respects your reduced-motion setting. Firefox removes a temporary add-on when you restart the browser.

## Preview the expressions offline

With Python 3 installed, run `python build.py` from the project folder. Open `dist/Proxena-preview.html` in your browser. You can choose each variation, pause the motion, and try the original emotes. The same command builds the Firefox package in `dist`.

## What the extension observes

Proxena observes visible activity indicators and the appearance of assistant turns to select idle, working, or speaking animations. Conversation text stays outside the extension. Avatar preferences are stored locally in Firefox. The avatar operates independently of an affective register.
