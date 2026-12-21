/* /duo/ — old Duo links and bookmarks. Duo is now Wren: one ongoing chat with Ada inside the normal Vela chat UI
   (loader.js section 7 finds or creates it and opens it in-app).
   - plain /duo/                    -> /#wren (loader.js opens the Wren thread without a reload)
   - /duo/?n=<id>, ?draft=, ?companion, or inside the Android app (native reply bridge)
                                    -> /duo/companion/ (Keeping track, Activity, Advanced, notification replies) */
(function () {
  'use strict';
  var q = new URLSearchParams(location.search);
  if (q.has('companion') || q.has('draft') || q.has('n') || window.VelaNative) {
    location.replace('/duo/companion/' + location.search);
    return;
  }
  var token = null; try { token = localStorage.getItem('token'); } catch (e) {}
  if (!token) { location.replace('/auth?redirect=%2Fduo%2F'); return; }
  // The old Duo page kept its own chat id; its chats were saved in a format Open WebUI 0.14 no longer stores. Forget it.
  try { localStorage.removeItem('duo.chatId'); } catch (e) {}
  location.replace('/#wren');
})();
