## P2 — Native reload or version switch can restart a previously loaded title at zero

At apps/mobile/src/Player.js:125–127 an authorization failure clears the native source. The sourceLoaded ref remains true, so selectedPosition at lines 45–48 reads the detached player's clock on reload or version change. A reset clock yields explicit start_ticks=0, bypassing history at line 202. The same window exists during rebind at lines 65–74. Capture the last valid position before detaching, mark the source unloaded, and use that captured position until the replacement source loads. Add a native regression that resets the clock on detach and checks both actions retain the prior position.

Static review only.

## Round 1 verification

P2 resolved. Player.js:66–74 captures the valid clock before detach and clears loaded state. Lines 46–49 reuse that position while detached. The native regression checks reload at 49 seconds and version change at 45 seconds after resetting the player clock. No additional P1/P2 finding in the reviewed change. Static re-review; the implementation report records 13 passing mobile tests.
