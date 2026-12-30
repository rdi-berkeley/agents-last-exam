"""Reference solution: the pre-restoration shot log / continuity report of the access copy, as an
archival assistant editor would deliver it. The authored entries use the print's presentation
timeline, including held frames; transitions through darkness are approximate.

Run as the agent, offline: ffprobe and PyAV measure the file (frame rate, duration, decoded
pictures, empty packets) and check a picture decodes at every entry's in point; the timecodes are
computed from those seconds as SMPTE drop-frame timecode at 30000/1001 fps with 00:00:00;00 at the
first frame; python-docx writes the log; LibreOffice renders it to PDF as a check.
usage: make_log.py <film> <storyboard.docx>
"""

import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

import av
import docx
from docx.enum.section import WD_ORIENT
from docx.shared import Pt

FPS = Fraction(30000, 1001)

# (scene, shot, in_s, out_s, framing, action, characters, on-screen text, notes)
ENTRIES = [
    ("0", "1", 0.0, 5.0, "Card", "Archive identification card, white lettering on black; fades out to black.",
     "—", "漫画 狼は狼だ (1931, 村田安司, 11分) / A Wolf is a Wolf (1931, Yasuji Murata, 11 min)", "Modern archive card, not original."),
    ("0", "2", 5.0, 6.04, "—", "Black spacer.",
     "—", "—", ""),
    ("0", "3", 6.04, 6.97, "—", "Blank film leader.",
     "—", "—", ""),
    ("1", "1", 6.97, 10.44, "Card", "Production card in an ornamental frame on a mottled ground; fades in.",
     "—", "文部省製作 (Produced by the Ministry of Education)", "Original card. 'NFC' logo lower right from here on."),
    ("1", "1b", 10.44, 11.61, "—", "Dark between cards.",
     "—", "—", ""),
    ("1", "2", 11.61, 17.25, "Card", "Main title over a mottled sky: a black wolf silhouette with open mouth standing on a hill, small animal silhouettes below.",
     "Wolf (title art)", "漫画 狼は狼だ (Manga: A Wolf is a Wolf), lettered right to left", "Fade in/out."),
    ("1", "3", 17.25, 18.62, "—", "Black.",
     "—", "—", ""),
    ("1", "4", 18.62, 20.45, "Card", "Credit card, horizontal lettering read right to left; fades out.",
     "—", "漫画・村田安司 (Manga: Murata Yasuji)", "Card very faint (underexposed); legible only with brightening."),
    ("1", "5", 20.45, 21.69, "—", "Dark before the first picture.",
     "—", "—", ""),
    ("2", "1", 21.69, 28.6, "LS", "Village of thatched-roof houses beside a large tree; dissolve.",
     "—", "—", "Dissolve midpoint at out."),
    ("2", "2", 28.6, 45.28, "LS", "In front of a white house with a hedge a white goat (short horns, beard) and a round, plump white raccoon dog with a bushy tail stand and talk, gesturing.",
     "Goat; raccoon dog (round villager)", "—", ""),
    ("2", "3", 45.28, 59.93, "LS", "The goat and the raccoon dog walk among tall bare trunks. The raccoon dog springs up, suddenly tall and black-coated; the goat jumps and falls.",
     "Goat; raccoon dog", "—", "Shape-change gag."),
    ("2", "4", 59.93, 61.96, "LS", "The raccoon dog looks back, grinning; the change is brief.",
     "Raccoon dog", "—", ""),
    ("2", "5a", 61.96, 66.3, "LS", "The goat alone reacts and gestures.",
     "Goat", "—", ""),
    ("2", "5b", 66.3, 68.54, "LS", "The raccoon dog, white again, alone.",
     "Raccoon dog", "—", ""),
    ("2", "5c", 68.54, 69.97, "Iris CU", "It calls out, pleading.",
     "Raccoon dog", "—", ""),
    ("2", "6", 69.97, 74.04, "Card", "Dialogue intertitle, vertical.",
     "—", "〝もう威かさないから勘辨しておくれよ…〟 (I won't scare you again, so forgive me)", ""),
    ("2", "7a", 74.04, 75.11, "Iris CU", "Return to the pleading raccoon dog.",
     "Raccoon dog", "—", ""),
    ("2", "7b", 75.11, 76.71, "LS", "The raccoon dog alone among the trunks.",
     "Raccoon dog", "—", ""),
    ("2", "7c", 76.71, 90.06, "LS", "The goat returns; the two face each other in the woods.",
     "Goat; raccoon dog", "—", ""),
    ("2", "8a", 90.06, 93.76, "CU", "Round fruit on branches.",
     "—", "—", ""),
    ("2", "8", 93.76, 106.57, "MS / LS", "A tree covered in round fruit; the raccoon dog butts the trunk and fruit showers down, then the goat butts it and more fruit falls.",
     "Goat; raccoon dog", "—", ""),
    ("3", "1", 106.57, 119.85, "LS", "A solid black wolf comes out of the bushes and prowls past the trees.",
     "Wolf", "—", ""),
    ("3", "2", 119.85, 126.09, "LS", "Back at the tree the goat and the raccoon dog sit among the fallen fruit and eat it.",
     "Goat; raccoon dog", "—", ""),
    ("3", "3", 126.09, 133.73, "LS", "The wolf walks across pale ground onto a rock outcrop and stands on it.",
     "Wolf", "—", ""),
    ("3", "4a", 133.73, 138.4, "LS", "The goat jumps and collapses flat by the fruit tree; the wolf bounds in.",
     "Wolf; goat; raccoon dog", "—", ""),
    ("3", "4b", 138.4, 141.84, "LS", "The raccoon dog runs in the pale woods.",
     "Raccoon dog", "—", ""),
    ("3", "4c", 141.84, 143.18, "LS", "Back to the wolf at the fallen fruit.",
     "Wolf", "—", ""),
    ("3", "4d", 143.18, 145.85, "LS", "Wolf races through dark trees.",
     "Wolf", "—", ""),
    ("3", "4e", 145.85, 149.38, "LS", "Chase through the trees with the raccoon dog ahead.",
     "Wolf; raccoon dog", "—", ""),
    ("3", "5a", 149.38, 157.06, "LS", "The raccoon dog hides as a ball among rocks; the wolf rears up.",
     "Wolf; raccoon dog", "—", ""),
    ("3", "5b", 157.06, 161.96, "LS", "Ball rolls down the slope.",
     "Raccoon dog", "—", ""),
    ("3", "5c", 161.96, 165.06, "LS", "It hits a tree and uncurls.",
     "Raccoon dog", "—", ""),
    ("3", "6a", 165.06, 169.77, "LS", "Wolf upright among the rocks.",
     "Wolf", "—", ""),
    ("3", "6b", 169.77, 178.21, "LS", "Back at the tree the wolf bends over the fallen goat, lifts it and carries it off.",
     "Wolf; goat", "—", "Fade out."),
    ("3", "7", 178.21, 180.78, "—", "Dark between sequences.",
     "—", "—", ""),
    ("4", "1", 180.78, 187.75, "Card", "Narrative intertitle, vertical.",
     "—", "其の夜、暴虐な狼に對する對抗策を協議する爲に村会が開かれました (That night the village council met to discuss measures against the violent wolf)", ""),
    ("4", "2", 187.75, 192.49, "LS / MS", "Night council indoors under a hanging lamp: village animals, goats among them, sit in a circle and confer.",
     "Goats; raccoon dogs; other villagers", "—", ""),
    ("4", "2b", 192.49, 207.31, "MS", "Closer moving view along the seated animals.",
     "Villagers", "—", ""),
    ("4", "2c", 207.31, 210.18, "MS", "In the row of villagers the raccoon dog has an idea.",
     "Raccoon dog; villagers", "—", ""),
    ("4", "3", 210.18, 214.45, "Card", "Dialogue intertitle.",
     "—", "〝あゝさうだ 好い考へがある あっしにお委せ下さい〟 (Ah, that's it! I have a good idea; leave it to me)", ""),
    ("4", "4", 214.45, 219.29, "MS", "The raccoon dog stands up and speaks to the council.",
     "Raccoon dog; council", "—", ""),
    ("4", "5", 219.29, 221.29, "Card", "Dialogue intertitle.",
     "—", "〝どうです、こんな風にやって………〟 (How about doing it like this...)", ""),
    ("4", "6", 221.29, 227.46, "MS", "Demonstrating its plan, the raccoon dog turns into a tall octopus-like figure with tentacles, then back.",
     "Raccoon dog; council", "—", ""),
    ("4", "7", 227.46, 232.0, "Card", "Dialogue intertitle.",
     "—", "〝これで狼の奴を威しておいて、きっと生捕にしてお目にかけます〟 (With this I'll frighten the wolf, surely capture it alive and show it to you)", ""),
    ("4", "8", 232.0, 234.47, "Iris CU", "Iris on the raccoon dog, hands on its belly, looking pleased with itself.",
     "Raccoon dog", "—", "Fade out."),
    ("4", "8b", 234.47, 236.07, "—", "Dark after fade.",
     "—", "—", ""),
    ("4", "9", 236.07, 239.77, "Card", "Narrative intertitle.",
     "—", "翌朝 (Next morning)", ""),
    ("4", "9b", 239.77, 241.01, "—", "Dark before fade-in.",
     "—", "—", ""),
    ("5", "1a", 241.01, 245.78, "LS", "Raccoon dog walks through woods.",
     "Raccoon dog", "—", ""),
    ("5", "1b", 245.78, 250.35, "ELS", "It crosses open grassland with a few trees.",
     "Raccoon dog", "—", ""),
    ("5", "2a", 250.35, 255.05, "LS", "Wolf stands and sits atop a rock ledge.",
     "Wolf", "—", ""),
    ("5", "2b", 255.05, 260.56, "LS", "The raccoon dog walks below the cliffs.",
     "Raccoon dog", "—", ""),
    ("5", "2c", 260.56, 263.53, "LS", "Back to the wolf turning on the ledge.",
     "Wolf", "—", ""),
    ("5", "2d", 263.53, 266.37, "ELS", "Wide mountain valley.",
     "—", "—", ""),
    ("5", "2e", 266.37, 267.73, "LS", "Wolf leaps off the ledge.",
     "Wolf", "—", ""),
    ("5", "3a", 267.73, 270.04, "LS", "The wolf drops among pillars of rock.",
     "Wolf", "—", ""),
    ("5", "3b", 270.04, 279.58, "LS", "Raccoon dog waits by a pale rock wall.",
     "Raccoon dog", "—", ""),
    ("5", "3c", 279.58, 280.25, "LS", "View into the rocks.",
     "—", "—", ""),
    ("5", "3d", 280.25, 281.05, "MS", "Wolf peers out of a crevice.",
     "Wolf", "—", ""),
    ("5", "3e", 281.05, 281.85, "CU", "Grinning face in the dark cleft.",
     "Wolf", "—", ""),
    ("5", "3f", 281.85, 283.35, "LS", "The raccoon dog jumps.",
     "Raccoon dog", "—", ""),
    ("5", "4", 283.35, 284.52, "Iris CU", "Iris on the raccoon dog calling out.",
     "Raccoon dog", "—", ""),
    ("5", "5", 284.52, 286.72, "Card", "Dialogue intertitle.",
     "—", "やい狼！ (Hey, wolf!)", ""),
    ("5", "6", 286.72, 289.32, "LS", "Unmasked wide shot: the raccoon dog becomes a large upright white bear.",
     "Raccoon dog", "—", ""),
    ("5", "7a", 289.32, 293.03, "LS", "Wolf walking along the rocks.",
     "Wolf", "—", ""),
    ("5", "7b", 293.03, 296.43, "LS", "Bear stumbles on a rock and shrinks back into the raccoon dog.",
     "Raccoon dog", "—", ""),
    ("5", "7c", 296.43, 297.83, "LS", "Wolf walks on.",
     "Wolf", "—", ""),
    ("5", "8a", 297.83, 299.67, "LS", "The raccoon dog becomes a tall white octopus-like figure with tentacles.",
     "Raccoon dog", "—", ""),
    ("5", "8b", 299.67, 302.6, "LS", "Wolf advances.",
     "Wolf", "—", ""),
    ("5", "8c", 302.6, 310.68, "LS", "Wolf crouches and snarls at the tentacled figure.",
     "Wolf; raccoon dog", "—", ""),
    ("5", "9", 310.68, 311.51, "Card", "Dialogue intertitle.",
     "—", "しまった！ (Oh no!)", ""),
    ("5", "10a", 311.51, 313.21, "LS", "Wolf leaps over the collapsing figure.",
     "Wolf; raccoon dog", "—", ""),
    ("5", "10b", 313.21, 316.95, "LS", "Back in its own shape the raccoon dog hurries along the rock wall.",
     "Raccoon dog", "—", ""),
    ("6", "1a", 316.95, 320.05, "LS", "Villagers waiting by a bare tree.",
     "Villagers", "—", ""),
    ("6", "1b", 320.05, 325.39, "LS", "The raccoon dog trudges alone through the woods.",
     "Raccoon dog", "—", ""),
    ("6", "1c", 325.39, 331.9, "LS", "It rejoins them by the tree.",
     "Raccoon dog; villagers", "—", ""),
    ("6", "2a", 331.9, 334.87, "Iris CU", "Three villagers.",
     "Villagers", "—", ""),
    ("6", "2b", 334.87, 342.61, "Iris CU", "Raccoon dog hangs its head.",
     "Raccoon dog", "—", ""),
    ("6", "2c", 342.61, 346.71, "LS", "Return to the group.",
     "Villagers", "—", "Fade out."),
    ("6", "3", 346.71, 347.51, "—", "Dark.",
     "—", "—", ""),
    ("7", "1", 347.51, 352.19, "Card", "Narrative intertitle; dissolves into the next shot.",
     "—", "秋も過ぎて冬が訪れました (Autumn passed and winter came)", ""),
    ("7", "2", 352.19, 364.9, "ELS", "A mountain valley with a small house, which dissolves from autumn grass to deep snow.",
     "—", "—", "Seasonal dissolve around 356.5 s; fade out."),
    ("7", "2b", 364.9, 366.4, "—", "Dark after fade.",
     "—", "—", ""),
    ("7", "3", 366.4, 371.0, "ELS", "Snowy village square by a two-storey building: the villagers dance in a ring holding hands; a squirrel sits in a bare tree.",
     "Villagers; squirrel", "—", ""),
    ("7", "4a", 371.0, 373.47, "MS", "Squirrel looking through a telescope in the tree.",
     "Squirrel", "—", ""),
    ("7", "4b", 373.47, 376.31, "Iris POV", "Rabbits dancing hand in hand.",
     "Rabbits", "—", ""),
    ("7", "4c", 376.31, 382.62, "MS", "Squirrel lowers the telescope, turns and raises it to look the other way.",
     "Squirrel", "—", ""),
    ("7", "5", 382.62, 396.5, "POV (telescope mask)", "Circular telescope view of snowy peaks and slopes; a line of tracks; the black wolf coming down the slope.",
     "Wolf", "—", ""),
    ("7", "6a", 396.5, 397.53, "MS", "Squirrel drops telescope and falls from tree.",
     "Squirrel", "—", ""),
    ("7", "6b", 397.53, 400.27, "MS", "It lands head first, gets up and calls.",
     "Squirrel", "—", ""),
    ("7", "7", 400.27, 403.17, "Card", "Dialogue intertitle.",
     "—", "〝狼が山を下りて来たぞーッ〟 (The wolf has come down the mountain!)", ""),
    ("7", "8a", 403.17, 403.7, "MS", "Squirrel dashes off.",
     "Squirrel", "—", ""),
    ("7", "8b", 403.7, 406.14, "LS", "A line of rabbits breaks up; they scatter by the building.",
     "Rabbits", "—", ""),
    ("7", "8c", 406.14, 408.04, "LS", "Other villagers running past.",
     "Villagers", "—", ""),
    ("7", "9", 408.04, 414.71, "LS", "The wolf walks across the snow below wooded slopes, leaving tracks.",
     "Wolf", "—", ""),
    ("7", "10", 414.71, 421.15, "MS", "A white squirrel with a large bushy curled tail climbs a ladder fixed to a house wall up to a box at the top.",
     "Squirrel", "—", ""),
    ("7", "11a", 421.15, 430.86, "LS", "Alarm: round villagers hurry between the thatched houses.",
     "Villagers", "—", ""),
    ("7", "11b", 430.86, 432.2, "MS", "Back to squirrel at top of ladder.",
     "Squirrel", "—", ""),
    ("7", "11c", 432.2, 435.7, "MS", "Round snouted villager by the square hearth leaps up; a cloud billows up and it tumbles off the raised floor.",
     "Villager", "—", ""),
    ("7", "11d", 435.7, 437.07, "LS", "It runs outside.",
     "Villager", "—", ""),
    ("7", "11e", 437.07, 439.67, "LS", "Small black figure darts into doorway.",
     "—", "—", ""),
    ("7", "11f", 439.67, 446.18, "LS", "White duck crosses the yard; rabbit runs past.",
     "Duck; rabbit", "—", ""),
    ("7", "12a", 446.18, 450.25, "LS", "Round villager hides in a wooden barrel by a house.",
     "Villager", "—", ""),
    ("7", "12b", 450.25, 454.92, "LS", "Wolf walks in the snowy woods.",
     "Wolf", "—", ""),
    ("7", "12c", 454.92, 461.33, "LS", "Small villagers run; the barrel tips over.",
     "Villagers", "—", ""),
    ("8", "1a", 461.33, 464.43, "LS", "Rabbit running.",
     "Rabbit", "—", ""),
    ("8", "1b", 464.43, 472.37, "LS", "Outside a house the rabbit collides with a long-tailed monkey, solid black with light face details.",
     "Rabbit; monkey", "—", ""),
    ("8", "1c", 472.37, 477.71, "LS", "The two run off together.",
     "Rabbit; monkey", "—", ""),
    ("8", "1d", 477.71, 480.01, "LS", "Activity by thatched houses.",
     "Villagers", "—", ""),
    ("8", "2a", 480.01, 483.22, "LS", "The pair hurry past a house.",
     "Rabbit; monkey", "—", ""),
    ("8", "2", 483.22, 495.9, "LS", "They hurry past houses to a door; a goat-like villager opens it and they go in.",
     "Rabbit; monkey; goat-like villager", "—", ""),
    ("8", "3a", 495.9, 502.87, "LS", "In a room with paper screens the black monkey stands before a goat-like villager on the raised floor and a rabbit; a round straw hat and straw coat hang on the wall.",
     "Monkey; goat-like villager; rabbit", "—", ""),
    ("8", "3b", 502.87, 506.41, "Iris CU", "Monkey in profile.",
     "Monkey", "—", ""),
    ("8", "4", 506.41, 510.48, "Card", "Dialogue intertitle.",
     "—", "〝ようごあす わっしに考へがあるから万事お委せなさい〟 (Very well. I have an idea, so leave everything to me)", ""),
    ("8", "5", 510.48, 511.81, "Iris CU", "Iris on the monkey.",
     "Monkey", "—", ""),
    ("8", "6", 511.81, 515.21, "LS", "The room again: the monkey before the goat-like villager and the rabbit.",
     "Monkey; goat-like villager; rabbit", "—", ""),
    ("8", "7", 515.21, 522.72, "LS", "Outside, the monkey walks off and waves; the goat-like villager and the rabbit watch from the doorway.",
     "Monkey; goat-like villager; rabbit", "—", "Fade out."),
    ("8", "8", 522.72, 523.86, "—", "Dark between sequences.",
     "—", "—", ""),
    ("9", "1a", 523.86, 533.8, "LS", "A second monkey joins the first among pale boulders.",
     "Monkeys", "—", ""),
    ("9", "1b", 533.8, 536.47, "LS", "Wolf looking from cliff edge by a bare trunk.",
     "Wolf", "—", ""),
    ("9", "1c", 536.47, 539.81, "ELS", "Small pale animals on far cliff top.",
     "Distant animals", "—", ""),
    ("9", "1d", 539.81, 551.42, "LS", "From the wolf down the cliff to a monkey climbing.",
     "Wolf; monkey", "—", ""),
    ("9", "1e", 551.42, 552.79, "LS", "Monkey arrives just below wolf.",
     "Wolf; monkey", "—", ""),
    ("9", "2", 552.79, 554.65, "Iris CU", "Iris on the monkey greeting the wolf.",
     "Monkey", "—", ""),
    ("9", "3", 554.65, 556.69, "Card", "Dialogue intertitle (the monkey).",
     "—", "〝こんにちは 狼の大将！〟 (Hello, chief wolf!)", ""),
    ("9", "4a", 556.69, 557.29, "Iris CU", "Return to monkey.",
     "Monkey", "—", ""),
    ("9", "4b", 557.29, 558.99, "Iris CU", "Wolf snarling.",
     "Wolf", "—", ""),
    ("9", "5", 558.99, 563.0, "Card", "Dialogue intertitle (the wolf).",
     "—", "〝なんだ、猿公か 好いところへ来たな……… そこ動くな！〟 (What, is that you, monkey? You've come at a good time... Don't move!)", ""),
    ("9", "6", 563.0, 565.1, "Iris CU", "Iris on the monkey speaking.",
     "Monkey", "—", ""),
    ("9", "7", 565.1, 575.68, "Card", "Dialogue intertitle: the monkey offers to take the wolf across.",
     "—", "〝冗談ちやありませんよ わたしは貴方の臣ちやありませんか、わし達は貴方を山羊の居る川向へお渡し申さうと思ってやって来たのです〟 (No joke! Am I not your subject? We have come to take you across the river to where the goats are)", ""),
    ("9", "8a", 575.68, 576.51, "Iris CU", "Monkey points.",
     "Monkey", "—", ""),
    ("9", "8b", 576.51, 579.05, "Iris CU", "Wolf responds.",
     "Wolf", "—", ""),
    ("9", "9", 579.05, 582.38, "Card", "Dialogue intertitle: the wolf agrees.",
     "—", "〝さうか 宜しい すぐ案内せい〟 (I see. Fine, lead the way at once)", ""),
    ("10", "1a", 582.38, 586.69, "LS", "Monkey and wolf at the cliff edge beside the tall bare trunk.",
     "Monkey; wolf", "—", ""),
    ("10", "1b", 586.69, 588.72, "LS", "Many black monkeys gather among the rocks.",
     "Monkeys", "—", ""),
    ("10", "2a", 588.72, 595.46, "LS", "Monkeys climb the trunk and link up.",
     "Monkeys; wolf", "—", ""),
    ("10", "2b", 595.46, 597.53, "LS", "Moving view along the line of monkeys on the cliff.",
     "Monkeys", "—", ""),
    ("10", "2c", 597.53, 600.37, "LS", "Wolf and monkey watching the chain at the trunk.",
     "Wolf; monkeys", "—", ""),
    ("10", "2d", 600.37, 603.74, "Iris CU", "Linked monkeys.",
     "Monkeys", "—", ""),
    ("10", "2e", 603.74, 605.14, "LS", "Back to wolf and monkey by the trunk.",
     "Wolf; monkeys", "—", ""),
    ("10", "3", 605.14, 612.81, "ELS", "A deep ravine between two cliffs: the chain of monkeys swings out from the treetop and spans the ravine.",
     "Monkeys", "—", ""),
    ("10", "4a", 612.81, 616.52, "LS", "Monkey sets off first; wolf waits on near cliff.",
     "Monkey; wolf", "—", ""),
    ("10", "4", 616.52, 619.59, "LS / MS", "The monkey walks across the chain of monkeys first, alone, while the wolf waits on the near cliff.",
     "Monkey; wolf", "—", ""),
    ("10", "5", 619.59, 621.72, "Card", "Dialogue intertitle.",
     "—", "〝しっかり頼むよ〟 (Hold on firmly, I'm counting on you)", ""),
    ("10", "6a", 621.72, 625.49, "LS", "Monkey goes on across the chain alone.",
     "Monkey", "—", ""),
    ("10", "6", 625.49, 628.16, "LS / MS", "The monkey reaches the far cliff and beckons to the wolf.",
     "Monkey; wolf", "—", ""),
    ("10", "7a", 628.16, 632.2, "LS", "Wolf steps onto chain from near edge.",
     "Wolf", "—", ""),
    ("10", "7b", 632.2, 636.7, "MS", "Wolf moving out along chain.",
     "Wolf", "—", ""),
    ("10", "8a", 636.7, 638.27, "POV", "Down to rocks in the streaked current far below.",
     "—", "—", ""),
    ("10", "8b", 638.27, 642.21, "MS", "Concentric rings widen about wolf crouching on chain.",
     "Wolf", "—", ""),
    ("10", "9", 642.21, 645.04, "LS", "On the far cliff the monkey gestures and raises both arms; the wolf on the chain.",
     "Monkey; wolf", "—", ""),
    ("10", "10a", 645.04, 646.35, "MS", "Chain parts beneath wolf; he drops.",
     "Wolf; monkeys", "—", ""),
    ("10", "10b", 646.35, 647.78, "ELS", "Wolf falls between cliffs; halves of chain swing down the faces and a white burst rises below.",
     "Wolf; monkeys", "—", ""),
    ("10", "11", 647.78, 651.52, "LS", "The villagers crowd a cliff top and cheer with raised arms.",
     "Villagers", "—", "Fade out."),
    ("10", "12", 651.52, 653.29, "—", "Dark after fade.",
     "—", "—", ""),
    ("11", "1", 653.29, 661.03, "Card", "Closing narrative intertitle.",
     "—", "それから 山の麓の村には再び幸福な日が返ってまいりました (After that, happy days returned to the village at the foot of the mountain)", ""),
    ("11", "1b", 661.03, 662.96, "—", "Dark.",
     "—", "—", ""),
    ("11", "2", 662.96, 666.17, "Card", "End card.",
     "—", "狼は狼だ 終 (A Wolf is a Wolf — The End)", "Last 'NFC' logo frame here."),
    ("11", "2b", 666.17, 671.2, "—", "Digital black before archive credit.",
     "—", "—", ""),
    ("11", "3", 671.2, 676.14, "Card", "Archive credit card in Japanese and English.",
     "—", "本作品は、平成28年度 文化芸術振興費補助金（美術館・歴史博物館重点分野推進支援事業）の「映画におけるデジタル保存・活用に関する調査研究」（BDCプロジェクト）により公開するものです。2017年（平成29年）1月 東京国立近代美術館フィルムセンター / The film was made available online as part of the National Project for the Sustainability of Born-Digital Cinema, supported by the Agency for Cultural Affairs, Government of Japan in the fiscal 2016. January, 2017. National Film Center, the Museum of Modern Art, Tokyo", "Modern archive card, not original."),
]


def timecode(seconds: float) -> str:
    """SMPTE drop-frame timecode at 30000/1001 fps, 00:00:00;00 at the first frame."""
    frames = int(round(Fraction(seconds).limit_denominator(1000) * FPS))
    d, m = divmod(frames, 17982)
    frames += 18 * d + (2 * ((m - 2) // 1798) if m > 1 else 0)
    ff, s = frames % 30, frames // 30
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d};{ff:02d}"


def measure(film: str) -> dict:
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=codec_name,width,height,avg_frame_rate:format=duration", "-of",
                            "default=noprint_wrappers=1", film], check=True, capture_output=True, text=True).stdout
    info = dict(line.split("=", 1) for line in probe.splitlines() if "=" in line)
    with av.open(film) as c:
        s = c.streams.video[0]
        empty = pictures = 0
        last = 0.0
        for p in c.demux(s):
            if not p.size:
                empty += p.pts is not None
                continue
            for f in p.decode():
                pictures += 1
                last = float(f.pts * s.time_base)
    for _, _, a, *_ in ENTRIES:
        with av.open(film) as c:
            s = c.streams.video[0]
            c.seek(int((a + 0.4) / s.time_base), stream=s)
            frame = next(f for p in c.demux(s) if p.size for f in p.decode())
            assert frame.width == 400
    assert info["codec_name"] == "theora" and 676 < float(info["duration"]) < 677
    return {"pictures": pictures, "empty": empty, "last": last, **info}


def write(out: Path, m: dict) -> None:
    d = docx.Document()
    sec = d.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    d.styles["Normal"].font.size = Pt(9)
    d.add_heading("Shot log and continuity report — pre-restoration", level=1)
    for line in [
        "Title: 漫画 狼は狼だ / A Wolf is a Wolf (1931), Murata Yasuji; production card: 文部省製作 (Ministry of Education).",
        "Element logged: access copy Yasuji_Murata-_A_Wolf_is_a_Wolf_(1931).ogv — Ogg, Theora 400x300, "
        f"{m['avg_frame_rate']} fps, Vorbis audio; duration {timecode(float(m['duration']))} ({float(m['duration']):.2f} s).",
        "Timecode: SMPTE drop-frame at 29.97 fps, 00:00:00;00 = first frame of the file. TC Out is the first frame of the next entry.",
        "Framing: ELS extreme long shot, LS long shot, MS medium shot, CU close-up, iris = circular mask, POV = point of view.",
    ]:
        d.add_paragraph(line)
    t = d.add_table(rows=1, cols=9)
    t.style = "Table Grid"
    for cell, h in zip(t.rows[0].cells, ["Sc", "Shot", "TC In", "TC Out", "Framing", "Action", "Characters",
                                         "Intertitle / on-screen text (transcription; translation)", "Condition / continuity"]):
        cell.text = h
    for sc, sh, a, b, fr, act, who, txt, note in ENTRIES:
        for cell, v in zip(t.add_row().cells, [sc, f"{sc}.{sh}", timecode(a), timecode(b), fr, act, who, txt, note or "—"]):
            cell.text = v
    d.add_heading("Condition summary", level=2)
    for line in [
        "Monochrome silent animation; the audio track is present but silent throughout (digital silence).",
        "A small 'NFC' archive logo is burnt into the lower-right corner of the picture from 00:00:08 to the end card.",
        f"The file holds {m['pictures']} pictures; {m['empty']} empty Theora packets repeat the previous picture, so times "
        f"are taken from presentation timestamps (last picture at {m['last']:.2f} s), not from a frame count.",
        "Opening identification card (0-5 s) and closing credit (from 671.2 s) are modern archive additions, not original material.",
        f"The credit card after the main title ({timecode(18.62)}-{timecode(20.45)}) is badly underexposed and almost invisible at normal brightness.",
        "Intertitles are vertical Japanese in pre-1946 kana usage; translations are working translations.",
    ]:
        d.add_paragraph(line, style="List Bullet")
    out.parent.mkdir(parents=True, exist_ok=True)
    d.save(out)


def check_render(out: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["soffice", f"-env:UserInstallation=file://{tmp}/profile", "--headless", "--convert-to", "pdf",
                        "--outdir", tmp, str(out)], check=True, capture_output=True, timeout=300)
        text = subprocess.run(["pdftotext", str(Path(tmp) / (out.stem + ".pdf")), "-"], check=True,
                              capture_output=True, text=True).stdout
    assert "00:00:00;00" in text and "狼は狼だ" in text, text[:500]


if __name__ == "__main__":
    film, out = sys.argv[1], Path(sys.argv[2])
    write(out, measure(film))
    check_render(out)
