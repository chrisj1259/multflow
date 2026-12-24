# Editing a shoot

1. **Make a folder** for the shoot in `ResolveMedia/projects/video/`. Give each card its own subfolder, because cameras reuse clip names.
2. **Copy the card** there from the Mac. Verify the copy, and keep a second backup, before you erase the card.
3. **Import from `~/ResolveLocal/projects/video/`**, not from the network share. Choose **Playback → Proxy Handling → Prefer Proxies**.
4. **Add music and effects** by saving them inside `~/ResolveLocal`, in the project's folder or in `audio`. The Mac uploads them to the PC and never replaces a different file there. Editing a song after it uploaded is reported as a conflict, not synced.
5. **Switch computers** by saving and closing the project on one, then opening it on the other.
6. **Export** with proxies turned off on the Deliver page.
7. **Finish** by quitting Resolve and opening the FileFlow app. Choose **Finish Project** to free laptop space. **Cache Project** brings full-size files back.
