幻想浪漫紀行 ―Phantasmagoria Trues― Practice Tool
=================================================

HOW TO USE
 1. Install Python 3.4 or newer, then double-click run_pt_practice.bat.
 2. Start Phantasmagoria Trues on dnh 0.12m. PT Practice attaches by itself and installs its hook.
 3. Restart the game script(backspace) so the hook is loaded.
 4. Practice values tab: set your values, press Apply (F5).
 5. Stage / boss section tab: choose Zone, Stage and an entry, press Apply (F6).
 6. Check "Keep this setup when the script restarts", then retry in the game to restart on the same section.
 7. To go back to main menu. Uncheck "Keep this setup when the script restarts".
 8. Close PT Practice when done to remove the hook.

FEATURES
 Live values
  * Live score, base, rate, multiply and red gauge.
  * If hook is installed. point items, rate items, lives, bombs, graze, 1UP/bomb gauge % and 1UP cycle are added to live view.
  * Small live window beside the game. Shows the affore-mentioned values.
  * Score format can be set to Japanese numbering (京 兆 億 万 点) or normal numbering(commas).
  * Hotkeys: F1 show/hide the program, F2 live window on/off, F5 apply values, F6 apply section.
    F1/F2 can be changed.

 Practice values
  * Rank(r.E.D Gauge), base, multiply, subrate, lives, bombs, 1UP cycle, 1UP/bomb gauge %, graze.
  * Values can be saved for use later.
  * "Copy live values" fills the fields from the running game. Useful when watching replays.

 Stage / boss section select
  * Zone: Standard, Advanced, Unlimited (Unlimited hides the Unseen Areas; Terminus has its own mode).
  * Start at any part, or jump to any midboss or stage boss.
  * Intros, Warning sign, any sort of animation/sfx is skipped for faster practice.
  * Can jump into a specific nonspell + spellcard.
  * Left/right choice routes are removed.
  * Unseen Area 2 can be selected from every part (6, 7A/B, 8A/B, 9, 10A/B, 11A/B, 12) and its midbosses. See the tree below.
  * Gauge held for 3x its normal time at the start to prevent auto release.
  * Can keep the same section settings when restarting to repeat the same section over and over.

 Clear bonus calculator
  * Stage clear bonus calculator for all stages.
  * Has "Fill from running game" button.

UNSEEN AREA 2 ROUTE TREE (A/B = two places of the same part)
                   0
                 /   \
               1       2
             /   \   /   \
           4       3       5
         /   \   /   \   /   \
       /       X       X       \
     /       /   \   /   \       \
   8A      7A      6       8B      7B
     \   /   \   /   \   /   \   /
       X       X       X       X
     /   \   /   \   /   \   /   \
   11A     10A     9       11B     10B
       \     \     |     /     /
           \   \   |   /   /
               \ \ | / /
                   12
				   
 6 = n1+s1+s2
 7 = n2+s2+s3
 8 = n3+s1+s3