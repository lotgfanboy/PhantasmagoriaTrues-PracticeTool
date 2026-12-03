PT Practice v0.9 for Phantasmagoria Trues (Danmakufu 0.12m)
============================================================================================================================================================
============================================================================================================================================================
NOTICE: THIS PROGRAM IS VIBECODED USING CLAUDE.
HOW TO USE
 1. Make sure Python 3.4 or newer is installed, then double click run_pt_practice.bat.
 2. Start Phantasmagoria Trues. PT Practice attaches by itself and installs its hook.
 3. Restart the game script once by pressing backspace to apply the hook.
 4. In the Values tab set your values and click on 'Apply' or F5.
 5. In the Section tab choose a Zone, a stage or a section. Then click 'Apply' or F6.
 6. Once PT Practice is closed. The hook is removed and the game will go back to normal.

FEATURES
 Live values
  * Live score, base, rate, multiply and red gauge.
  * If hook is installed. point items, rate items, lives, bombs, graze, 1UP/bomb gauge % and 1UP cycle are added to live view.
  * Small live window beside the game. Shows the affore-mentioned values.
  * Score format can be set to Japanese numbering (京 兆 億 万 点) or normal numbering(commas).
  * Hotkeys can be rebinded to anything in the Hotkeys tab.

 Hotkeys
  * F1 Shows/hides main program window.
  * F2 Shows/hides live values gadget.
  * F3 ends the current boss pattern/spellcard.
  * F4 triggers an instant game over for fast replay saving.
  * F5 Applies set practice values.
  * F6 Applies set stage section boss.

 Practice values
  * Rank(r.E.D Gauge), base, multiply, subrate, lives, bombs, 1UP cycle, 1UP/bomb gauge %, graze are adjustable.
  * Values can be saved or returned to default.
  * Values can also be copied from live runs or replays.

 Section select
  * Zone: Standard, Advanced, Unlimited(Unlimited hides the Unseen Areas, Terminus is on its own).
  * Start at any part, or jump to any midboss or stage boss.
  * Intros, Warning sign, any sort of animation/sfx is skipped for faster practice.
  * Can jump into a specific nonspell + spellcard.
  * Left/right choice routes are removed.
  * Unseen Area 2 can be selected from every part (6, 7A/B, 8A/B, 9, 10A/B, 11A/B, 12) and its midbosses. See the tree below.
  * Gauge held until the player collects an item or shoots an enemy.
  * Can keep the same section settings when restarting for a quick restart.

 Replays
  * With the hook installed, a replay recorded through PT Practice will only work in PT Practice.
  * "Use these values" loads the replay's values into the Practice tab.

 Enemy queue tab
  * The engine's 256 enemy slots as small squares (16 x 16), in run order, updated live.
  * Enemies whose shots have zero delay are magenta; cancellers red; vanishing grey; others blue.
  * An amber outline marks an enemy that runs after a canceller in the same frame.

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