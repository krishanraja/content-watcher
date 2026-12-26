# Quality manual

**What this repository makes.** A text reading of any post Krish pastes or file he drops: the words, the screen text, the shots, the sound and stills. It also makes transcripts that say who spoke, timelines of his feedback recordings, and smaller video files.

**What 11 out of 10 means.** Thirty real public posts are frozen, with words, screen text, slide order and speakers checked once by a person: 8 Instagram, 8 YouTube, 6 TikTok, 4 LinkedIn and 4 articles. Every change gets at most 10% of clear words wrong, every slide in order, no transcript in the wrong language, and a named reason for anything missing. Each week one fresh link per platform is read within 15 minutes. The 15 minutes is Krish's ([North Star](NORTH_STAR.md)). The set and the 10% are proposals.

**Where it stands, 24 December 2026.** That set does not exist. Delivery last read 60%, 3 of 5 links on time, on 19 November; no link has been pasted since 18 November ([NOW.md](../NOW.md)). Accuracy on a real recording has been measured once, on 4 December, on 120 seconds. Everything a pull request checks is made-up media.

## How to use this

1. Pick one part below and read its entry.
2. Follow [The loop](#the-loop). Change one thing.
3. Prove it with the named check, then on a real post where the entry says the check cannot tell.
4. Write the reading back into **Last result** with its date and where it came from. If something got through, add a row to the misses table.

Every test below runs in the `tests` job of `.github/workflows/checks.yml` on every pull request. `tests/test_nothing_skipped.py` fails that job if any of them is skipped because a tool is missing.

## The parts

### Fetching a pasted link

- **Bar.** Every link Krish pastes comes back as its own media, or as its words, or with a reason he can act on. Free methods run before paid ones, and Instagram and YouTube Shorts come first (Krish, 24 October, [DECISIONS.md](DECISIONS.md)).
- **Good.** 28 October: a new step fetched all 16 slides of his age-restricted carousel, which had failed three times (commit 2150b0e).
- **Bad.** 28 October: that same post was reported as "other" when the real reason was a login wall, because the last step hid it (commit 2e129a7).
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_fetch.py tests/test_cw_urls.py tests/test_cw_session.py`. They pin the order of every chain, slide order and the failure reasons, on recorded answers. They cannot tell when a platform has changed its page.
- **Judge.** The platform itself, on a fresh link. Control Center counts the result, outside this repository.
- **Last result.** All time to 21 December: Instagram 9 of 9 and YouTube 11 of 11 read. All 7 failures were plain web links, 5 of them private Drive or Docs files, which Control Center has filed itself since 29 November. No TikTok or LinkedIn link has ever arrived ([NOW.md](../NOW.md)).
- **Raise it.** Run `content-watch fetch` on one public TikTok and one public LinkedIn post from a home computer and write down which method answered. A paid step runs only if the free ones fail, inside his $5 monthly cap. Then paste one article, a route that has carried no real link since it was built on 21 December.
- **Stop when.** Every platform has a real link read in the last week. Do not add a method to a chain whose first step still works.

### Spoken words and language

- **Bar.** Words in the language that was spoken, never a dub's. For accuracy no mark has been set: 10% of words wrong on clear speech is the proposal above.
- **Good.** 28 October: 0 of 51 words wrong on a 46-second screen recording with a robot narrator ([history](history/NOW-changes.md)).
- **Bad.** 31 October: an English Short was stored with an Arabic transcript, taken from YouTube's automatic dub (commit 0836186).
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_read.py tests/test_cw_language.py`. The first reads a 58-word script aloud with a robot voice and fails if more than a quarter of the words are wrong. The second proves that a transcript in another language than the screen text is withheld. Neither hears music, an accent or two people at once.
- **Judge.** A person who writes down the words before seeing the transcript. Agreement between two speech tools is no proof (README, "The second speech kernel").
- **Last result.** 24 December: 8 of 58 words wrong on the robot script (6 to 9 across four kinds of processor), with the smallest speech model; readings use a larger one. 4 December: 30% on 120 seconds of a real conversation, with the setting readings use. The README says that count reads high.
- **Raise it.** Take ten public posts, write down their words by hand, and count the wrong ones with `word_errors` in `tests/cw_helpers.py`. Until that is done, no change of speech setting can be called better. Then compare the settings in the README's table on those ten.
- **Stop when.** The ten posts reach 10%, or a slower setting gains less than a point. Slower is no proof: on 4 December the setting readings used before got 41% wrong at 0.7 times real time, and the one they use now 30% at 1.9.

### Pasting, filing and the watch loop

- **Bar.** A pasted link becomes a card with a full reading within 15 minutes, with no manual step, 100% of the time (Krish, 14 November, [North Star](NORTH_STAR.md)). A post is filed once. No window opens on his computer, and he never has to copy a log.
- **Good.** 28 October: an Instagram reel put back in the queue was claimed, fetched, read and reported in under two minutes, with its earlier copy reused ([history](history/NOW-changes.md)).
- **Bad.** 25 and 26 October: both home computers stopped at 08:00 and pressing Run did nothing. On 28 October Krish said: "i should never really need to copy and paste log files to you like this, ever, this is ridiculous" (commit 827475f).
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_watch.py tests/test_cw_cloud.py` and `python -m unittest tests.test_cw_windowless`. They prove one copy per post, three tries for a dropped file, an end to every run, and no window on Windows. They use a pretend engine, so they cannot show that a real link arrives in time.
- **Judge.** Control Center, which reads the number from the request and reading records each day.
- **Last result.** 60% on 19 November. All time to 21 December: 28 links, 21 read, 19 of those within 15 minutes ([NOW.md](../NOW.md)).
- **Raise it.** Get a fresh reading: one pasted link measures the week. Before that, run `content-watch doctor` on the worker and check that its installed copy is at main. The worker takes links first, and on 4 December its copy was 28 commits behind and had to be pulled by hand.
- **Stop when.** Four weeks in a row with links in them read 100%.

### Screen text and slide order

- **Bar.** Every slide in the order it was posted, and every caption a viewer can read. The order is a rule in [READ_FORMAT.md](READ_FORMAT.md). No mark has been set for the text.
- **Good.** The three-slide carousel built in `tests/test_cw_read.py`: ONE IDEA, SECOND POINT and 42% come back in order.
- **Bad.** 24 December, on a made-up carousel: the computer was busy, the text reader ran out of its 60 seconds on slide 2, and the reading said the slide had no text. None is recorded on a real post. READ_FORMAT.md names what is known to be missed: light text on a coloured button, and a caption over a busy moving picture.
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_read.py`. It reads large plain text off generated slides, a title card and a two-page PDF. It also makes the text reader run out of time on a picture, a video, a later slide, a PDF and a timeline, and fails unless each reading says so. The post's reading does not say which slide; that slide's own reading does. It has no small type, no styled captions and no photographs behind the words.
- **Judge.** A person with the post open beside its `read.md`.
- **Last result.** Never measured on a real post.
- **Raise it.** Take one real carousel and one captioned reel. List by hand every line of text in them and count what the reading missed. Then fix the largest group in `content_watcher/read/visual.py` and add that kind of picture to the test. Then try one thread for the text reader (`OMP_THREAD_LIMIT=1`): on the busy computer above, the same slide took 105 seconds without it and 0.3 with it, and the words were the same.
- **Stop when.** What is left to miss would not change what a card says about the post.

### Timelines and stills

- **Bar.** A still for each moment that matters, at most 40 (120 for a feedback recording), with what was said and shown at each. A timeline never fails or delays a reading by more than 240 seconds ([READ_FORMAT.md](READ_FORMAT.md)). At most 8 stills go on to taste-engine, and never into Krish's own folders.
- **Good.** 28 October: 6 of 6 scripted screen changes each got a still within 0.75 seconds ([history](history/NOW-changes.md)).
- **Bad.** Before 28 October a video kept two stills, used captions or transcription but never both, and tagged nothing (commit 6b9baac).
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_timeline.py tests/test_inspiration.py`. They prove the limits, the budget and the folder rules on generated video. They do not say whether a still is the one a person would have picked.
- **Judge.** Whoever uses the stills: a person tagging the card, who did not choose them.
- **Last result.** 28 October, on one recording made for the purpose. Never measured on a real reel.
- **Raise it.** For three real reels, mark the moments that matter by hand before looking, then count how many have a still within a second. Then change one weight in `WEIGHTS` in `content_watcher/inspiration.py`, which picks the 8.
- **Stop when.** The stills alone let somebody retell the video.

### Shots, movement, sound and pace

- **Bar.** Cuts within 0.15 seconds of the real ones, a punch-in at the same angle found, a light flash or a fast move never called a cut, the right kind of camera move, and a missing measure named as missing. The 0.15 is the test's.
- **Good.** 26 December, on twelve drawn clips with fifteen known cuts: the frame-difference finder found 13 with 2 false cuts, and named the two-frame flash a flash. The scene score found 8 with 3 false cuts, and neither punch-in. Four of those five extra cuts are one drawn punch-in at two sizes; without those two clips it is 9 of 11 against 8 of 11. The README has the table.
- **Bad.** The same table: both finders missed both one-second dissolves, both called the eight-frame whip pan a cut, and the frame-difference finder read the end of a four-frame flash as a cut. None is recorded on a real post. READ_FORMAT.md says music is not told apart from speech, and a chart is not recognised.
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_read.py tests/test_cw_cuts.py`. The first covers cuts, one push-in, one pan, loudness and the first three seconds. The second runs the test cases of the finder this one was ported from, draws the twelve clips and fails if the frame-difference finder stops finding more true cuts than the scene score with no more false ones. Neither covers faces, tilts or handheld footage, and every clip is a test pattern.
- **Judge.** A person counting cuts with the video open.
- **Last result.** 26 December, drawn clips only: 13 of 15 against 8 of 15. That table made the frame-difference finder the default, by the rule written before it was run: more true cuts and no more false ones. It is weaker evidence than that sounds: the clips were drawn in the same session by the hand that ported the finder, a review found that one was changed after early runs, and the lead without the two punch-in clips is one cut. Never measured on a real post, so the default is provisional.
- **Raise it.** Count the cuts in three real Shorts by hand and score both finders on each with `content-watch bench-cuts --clip <file> --cuts <times>`, on the machine that holds them. If the scene score wins there, set `CONTENT_WATCH_CUT_FINDER=scene_score` and write the counts here. A slow fade needs its own test: neither finder sees one. Then add faces to the test.
- **Stop when.** Cuts per minute is within one of the hand count on those three.

### What a rebuild needs: word boxes, shot grades and the event map

- **Bar.** The standalone timeline (`content-watch timeline`) keeps every word's timing, every face sample and where each on-screen word sits; gives each shot its camera setup, grade and motion; and maps what appears, flashes and holds, with the sound's hits and beat. A feedback recording costs what it did before, because its timeline still finds its cuts with the scene score and runs none of the added measures. A reading costs more than before: its cuts now come from the frame-difference finder, which decodes every frame once and holds each as 2,304 grey levels (about 2.3 KB a frame). No mark has been set for how close any of these is to what a person sees.
- **Good.** 26 December: on a drawn clip a box appearing on frame 13, a one-frame flash on frame 30 and a cut on frame 50 each came back on its own frame, in the right cells of the grid. On five synthesised click tracks the onsets, beats and tempo were the same, number for number, as the code they were ported from, run beside it.
- **Bad.** None recorded on a real video. On a 100-second drawn clip at 1080 by 1920 the measures added about 42 seconds to the command. READ_FORMAT.md names what is known to be weak: a low-confidence beat list from irregular hits, loose boxes around stylised captions, and a setup that a flat wall cannot match.
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_measures.py tests/test_cw_cuts.py tests/test_cw_feedback.py`. They prove each measure on drawn pictures and synthesised sound, that a failed measure is named and the timeline still comes out, that a reading's timeline and a feedback timeline carry none of the added fields, and that the frame-difference finder and the added measures never run on a feedback recording. They do not say whether a grade, a box or a beat is right on real footage.
- **Judge.** Whoever rebuilds a cut from the sheet: a person with the video open beside `timeline.md`, and content-engine's video engine once it reads these fields.
- **Last result.** 26 December, on drawn clips and synthesised sound only. Never measured on a real video.
- **Raise it.** Run `content-watch timeline` on one of Krish's own published cuts, on the machine that holds it. Mark by hand its cuts, the shots that return to an earlier angle and three captions' positions, and count what the timeline got wrong. Fix the largest group, and add that kind of picture to the test.
- **Stop when.** Somebody can lay out the same cut, shot for shot and caption for caption, from `timeline.md` alone.

### Rebuild sheets, proposed clips and match scores

- **Bar.** `content-watch rebuild` gives each shot its timing, camera setup, text boxes, pace, grade and sound hits, and says nothing the timeline did not measure. `content-watch clips` proposes only stretches that measure above the recording's own average, and proposes nothing when none does: a recording that is the same all the way through, screen events and sound hits included, gets an empty list. `content-watch match` scores a video against itself at exactly 1, and fails a video with one wrong element even when its mean is high. No mark has been set on a real video for any of the three.
- **Good.** 26 December, on drawn clips: a white box drawn into one corner of a copy left the mean at 0.986 and dropped the worst cell's 5th percentile to 0.33, so the match failed on the cell and named `r3c3`. A cut moved by a second came back as one missing cut and one extra. On a drawn five-minute recording the one stretch with three times the words and all the screen events was proposed first, starting on its first sentence.
- **Bad.** 26 December, found while testing: the ported comparison scored a clip against itself at 0.907 on two frames, because a frame time worked out in seconds rounded down on one side and the frames were paired one apart. Frames are now paired by whole numbers and a test holds a clip against itself at 1. A first version of the clip score counted words for each second of the clip, which made every clip beat the average just by being cut to its sentences' edges; speech is now counted for each second of speaking. A review the same day found the same fault left in two measures: screen events and sound hits were still counted for each second of the clip, so a drawn recording with one event at every sentence and nothing else going on was given five clips at a ratio of 1.06. They are now counted over the clip and half of the pause on either side of it, and a count within one event of the recording's rate is the average. The review also found that `match --offset` lined up the picture and then compared the two sounds from zero, so a rebuild correctly lined up 0.4 s late failed on its sound; the offset is now taken off the sound as well.
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_rebuild.py tests/test_cw_match.py`. They prove the arranging on timelines written by hand, the empty results, the pairing of frames, the cut comparison and the exit codes. They do not say whether a sheet is enough to rebuild a real cut, whether a proposed clip is worth posting, or whether the marks suit real footage.
- **Judge.** For the sheet, whoever rebuilds a cut from it: content-engine's video engine and the person checking its result. For clips, the person who would post one. For the match, a person looking at the worst-moment pictures beside the score.
- **Last result.** 26 December, on drawn clips and hand-written timelines only. Never run on a real video.
- **Raise it.** Rebuild one of Krish's own published cuts from its `rebuild.md`, run `content-watch match` on the two, and write down the three numbers and whether the worst-moment pictures show what a person would call the difference. Then set the marks from that.
- **Stop when.** A rebuild that a person calls the same cut passes the match, one they call different fails it, and both verdicts are written here with their numbers.

### Transcripts that say who spoke

- **Bar.** Each line under the person who said it, and nothing leaves the computer. No mark has been set.
- **Good.** 4 December: an enrolled voice was named on all four of its lines in a 24-minute conversation (README, "Transcribing a conversation").
- **Bad.** The same recording: 12% of words sat under the wrong speaker. They were mostly short replies inside somebody else's turn, which a 1.5-second window cannot separate.
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_speakers.py tests/test_cw_speech_bench.py`. They use invented voices and pretend models. No test hears two real people.
- **Judge.** Somebody who was in the conversation.
- **Last result.** 4 December: 88% of words under the right speaker, one recording.
- **Raise it.** Run `content-watch bench-speech` on a recording that already has a checked transcript, and score both kernels against it. Until then the default stays. Then give `--speakers` whenever the number is known.
- **Stop when.** Only one-word replies are wrong.

### Feedback recordings

- **Bar.** Each problem Krish says aloud has the screen he was looking at beside it. The recording never reaches taste-engine (Krish, 28 October, [history](history/NOW-changes.md)).
- **Good.** 28 October: 6 of 6 spoken problems tagged, each with its still.
- **Bad.** None recorded on a real recording. The problem words are a short list in `content_watcher/timeline/tags.py`, so sarcasm is missed.
- **Check.** Blocks the merge: `python -m unittest tests/test_cw_feedback.py tests/test_cw_timeline.py`. They prove the recording is read where it lies and that nothing reaches the engine's inspiration routes. They do not measure what was missed.
- **Judge.** Krish, who knows what he meant. The person who fixes the product is the second reader.
- **Last result.** 28 October, on one 46-second recording with a robot narrator. No result from a real one is recorded here.
- **Raise it.** Take the next real recording and list by hand every complaint in it. Count how many carry a tag, and add the words that were missed to `tags.py`, each with a test.
- **Stop when.** Every complaint on the list has its still, tagged or not. The words are in the timeline either way.

### Smaller video files

- **Bar.** Smaller than the source, the same length within 0.75 seconds or 0.2%, sound kept, and every frame decodes (`verify_media` in `video_compression/engine.py`). The source is never touched.
- **Good.** None kept here. Finished files stay on the user's computer, each with a verification report beside it.
- **Bad.** None recorded.
- **Check.** Blocks the merge: `python -m unittest tests/test_integration.py tests/test_core.py tests/test_prompt_contract.py`. They compress, cut and fully decode a small generated video. They do not say whether a face still looks right.
- **Judge.** The person who asked for the file, watching it at full size.
- **Last result.** Never measured with a real user ([STATE.md](STATE.md)).
- **Raise it.** Run the first real session from [the opening prompt](../COPY-PASTE-PROMPT.md) and compare the estimate with the final size. Then file what went wrong as [the learning loop](LEARNING.md) says.
- **Stop when.** The file fits its purpose. It does not move the North Star, so leave it alone unless somebody needs it.

## The loop

The steps are in [Turning feedback into learning](LEARNING.md#turning-feedback-into-learning): reproduce it on a small safe example, add a test, fix the smallest thing, run everything. The speech table in the README is the example to copy: one recording, one change at a time, speed and wrong words side by side. Three things are particular to this repository:

- Measure before you change anything. A fixture proves the code. Only a real post proves the reading.
- Never put a real post's media, author or words in a test. Public posts belong to other people, and this repository is public ([the fixtures' rule](../tests/fixtures/README.md)).
- A merge does not reach every machine at once. Home computers are kept at main by content-engine's recordings pass ([history](history/NOW-changes.md), 28 October). The worker's copy is pulled by hand (AGENTS.md, "The worker").

## Focus on

- A mark for accuracy. Delivery can read 100% on wrong words. The one real reading was 30% wrong (README, 4 December).
- TikTok and LinkedIn on real links. Both chains are proven only by recorded answers and one cloud run ([FALLBACKS.md](FALLBACKS.md)).
- One fresh pasted link. The last was on 18 November ([NOW.md](../NOW.md)).
- Instagram and YouTube Shorts before anything else: "Instagram and YouTube Shorts are the main ones, you need to find a reliable way" (Krish, 24 October, [DECISIONS.md](DECISIONS.md)).

## Avoid

- Calling a platform working because its tests pass. They never reach it.
- Quoting the 60% as this week's. It was shown that way for a month (commit 2dfe671).
- Letting a test skip quietly. The spoken-words and PDF tests were skipped on every pull request until 24 December.
- Taking the first caption file by name. That is how the Arabic transcript got in (commit 0836186).
- Reporting "other" when an earlier step gave a real reason (commit 2e129a7).
- Asking Krish for a log. The recordings pass already sends the log's class names to the engine ([history](history/NOW-changes.md), 28 October).

## Misses that became checks

| Date | What got through | What stops it now |
|---|---|---|
| 26 October | Two home computers hung and logged nothing | `tests/test_cw_watch.py`: every run ends and says where it stopped |
| 28 October | Black windows opened over Krish's work for minutes | `tests/test_cw_windowless.py`, on a real Windows machine |
| 28 October | A login wall reported as "other" | `tests/test_cw_fetch.py` |
| 28 October | A second try was given different bytes and would have filed a second copy | `tests/test_cw_watch.py` and `tests/test_cw_cloud.py` |
| 31 October | An Arabic transcript of an English Short | `tests/test_cw_language.py` and `tests/test_cw_fetch.py` |
| 21 December | No workflow ran the test suite | The `tests` job in `.github/workflows/checks.yml` |
| 21 December | One dropped connection ended the whole chain, and a cut-off file passed as whole | `tests/test_cw_fetch.py` |
| 22 December | A dropped sound file was read by nothing | `tests/test_cw_watch.py` |
| 24 December | Losing a third of the speech still passed the spoken-words test, which looked for one word | `tests/test_cw_read.py`: at most a quarter of 58 words wrong |
| 24 December | Two tests were skipped on every pull request | `tests/test_nothing_skipped.py` |
| 24 December | A picture the text reader had no time for was filed as having no words | `tests/test_cw_read.py`, `UnreadTextTests` |
| 26 December | A punch-in at the same angle and a dim hard cut were never found, and a light flash was counted as a cut | `tests/test_cw_cuts.py`: the bench table, on drawn clips |
| 26 December | A video compared with itself scored 0.907 on two frames, paired one frame apart | `tests/test_cw_match.py`: every frame is paired with its own number |
| 26 December | Every proposed clip beat the recording's average just by being cut to its sentences | `tests/test_cw_rebuild.py`: an even recording proposes nothing, with and without screen events and sound hits |
| 26 December | `match --offset` judged the sound as if no offset had been given, and failed a rebuild that was lined up | `tests/test_cw_match.py`: a copy with picture and sound both late passes with the offset and fails without it |
| open | A reading of a real post with wrong words, missed captions or missed cuts | no check yet |
| open | A platform changes its page and a chain stops working | no check yet; the weekly number shows it once a link is pasted |

## Open

- The set of thirty real posts. A session can choose them and draft the answers; a person has to check them. The answers can live in this repository as counts and marks. The media and the words cannot, so running the set needs a private copy on one of Krish's machines.
- The accuracy mark. Krish sets it, once ten posts have been measured and he can see what 10% and 30% look like.
- Whether the path still works today. Krish pastes one link; Control Center reads the rest.
- Whether the worker runs what is on main. Read live on the worker.
- Which cut finder is better on real footage. The default changed on 26 December on drawn clips alone, drawn by the session that ported the new finder; three hand-counted Shorts settle it, with `content-watch bench-cuts --clip`.
- Whether the match marks suit real footage, and whether a proposed clip is one a person would post. Both wait for a real cut and a real long recording on a machine that holds them.
- Which speech kernel is better at telling voices apart. Krish picks from the numbers of `content-watch bench-speech`; no real recording has been through it.
