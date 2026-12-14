# Proxena Pulse

**AI Polyphonic Conductor for Emotional Affective Registers**

A writer leaves a ghost waiting at a bus stop. The conversation turns to taxes. When the writer comes back to the story, who remembers to send the bus?

Proxena Pulse explores the difference between remembering a fact and recognizing an unfinished idea worth returning to. The interesting part is timing. Bringing up the ghost during the tax question would be a failure, even with perfect recall.

![The Heartpan. Eight affects surround a figure carrying a vessel. Each branches into three possible forms of expression.](docs/Heartpan.png)

*The register remembers. The assistant plays.*

## The experiment

The **Affective Register** holds a short reason why something still matters. Each affect can carry 0–10 points. All eight share **25 points**. A full register earns nothing. Making room requires an explicit choice, and no score obliges anyone to speak.

The **Heartpan** suggests ways to express that significance. A single moment can call for several affects at once. Curiosity might lead to a question, Play might change its wording, and Reverence might suggest leaving the moment alone.

| Affect | Possible expressions |
| --- | --- |
| Curiosity | Inquiry, exploration, speculation |
| Appreciation | Gratitude, honor, affectionate play |
| Concern | Attentiveness, caution, firmness |
| Play | Amusement, whimsy, mischief |
| Skepticism | Doubt, challenge, restraint |
| Friction | Candor, diplomacy, conviction |
| Harmony | Attunement, cultivation, sharing |
| Reverence | Tenderness, wonder, restraint |

The research question is whether carrying a reason to return to an idea helps an assistant choose a fitting moment more often than ordinary conversational memory alone. **This release demonstrates the design. It does not establish that a model makes that choice independently.**

## Try it locally

[Download Proxena Pulse as a ZIP](https://github.com/ChorusReef/Proxena/archive/refs/heads/main.zip). The rehearsal uses Python 3.10 or newer and its standard library. No package installation, account, API key or browser extension is required.

1. Extract the ZIP. On Windows, double-click `start_polyphonic.bat`. On macOS or Linux, run `python3 polyphonic_local.py` from the extracted folder.
2. Select **Run demo** to continue the Heartpan debate, or **Continue** for one contribution at a time. Select **PROXENA** to inspect the unresolved issue behind the four points of Friction.
3. Choose **Try audition** and then **Run audition**. Reply in your own words and select **Review audition** to see how the experiment interpreted that particular response.

The launcher opens a local browser tab, normally at `http://127.0.0.1:8765/room`. Use the address printed in the terminal if that port is busy. Press Ctrl+C in the launcher to shut down the local server.

![Adjutant showing a simulated Heartpan discussion, a disputed claim on the Score and four of 25 register points in use.](docs/Adjutant.png)

## How a room works

**Adjutant** is the conducting role intended for Dot. The speakers in this prototype are fictional performances, scripted or entered manually. Their names identify roles in the demonstration. Dot, ChatGPT and other providers are not connected to the room.

- The **Archive** keeps the conversation. Select a marker to return to a contribution.
- The **Score** tracks positions, decisions, disagreements, open questions and the next Cue. Select an entry to see its source. You decide whether a proposed decision becomes settled.
- A **Cue** gives one participant the context for one turn. Select a mask to correct how a reply was portrayed. Use **Stop** to cancel waiting Cues.
- **Roundtable** tests a disagreement about memory. **Roleplay** separates two characters’ private knowledge. **Panel** preserves a minority objection when four reviewers lean the other way.

### Affective Form Audition

Try typing this in the room.

> Dot, audition a lighter way to ask the Heartpan question.

The experiment sketches three possible forms and scores each for recognizability, emotional movement, ease for the reader, novelty and fit. Only the winner gets written. One check of its shape and length runs before display. The other sketches stay behind **Review audition**.

Your next message in that room creates one contextual `ResonanceEpisode`. Local rules estimate whether the response was engaged, corrected, redirected, approved, rejected or ambiguous. They do not train a model or turn one response into a permanent preference.

Automatic auditions are off. To test an opening manually, try `Dot, audition opening` in a running room with an active affect. The templates cover a limited set of topics and forms. They cannot judge a conversation the way a live model might.

## Privacy and files

**Backstage** offers reduced motion, workspace export and restore, and the classic Polyphonic Conductor editor. The public build has no browser helper. The classic editor supports manual transfer and an optional model server that you configure separately. Review any character information before sharing it.

Room changes save locally beside the classic world in `polyphonic_state.adjutant.polycond.json`. On Windows the default folder is `%LOCALAPPDATA%\Proxena Pulse\data`. Private Cues are hidden from other characters but visible to the workspace owner. A full room backup contains those Cues, audition sketches and response records. Keep it private.

## Explore the code

- [Affective register, Cues and Score](adjutant.py) · [Fictional rehearsals](room_demos.py)
- [Form selection and listening](audition.py) · [Resonance episodes](resonance.py)
- [Local workspace storage](room_store.py) · [Offline tests](tests/)

Run `python -m unittest discover -s tests` and `python polyphonic_local.py --self-test` from the project folder. Use `python3` if required by your system.

The earlier [Moiraine companion edition](https://github.com/ChorusReef/Proxena/tree/2e2c3575e67deb449b22519440b10d821005ad94) remains in the repository history. Proxena Pulse builds on Polyphonic Conductor. See [LICENSE.txt](LICENSE.txt) for the software license.
