# Editing a shoot

Plug in the card and import it. Edit from `~/ResolveLocal`. Finish the project when you want the space back.

On a Windows editing computer (experimental) there is no app: copy cards with Explorer into `ResolveLocal\projects\video\<project>`, and finish with [commands](setup-windows-editor.md#commands).

## 1. Import the card

Keep the PC on and reachable.

1. Connect the card or camera. It appears in the multflow menu bar panel.
2. Choose **Import**. Pick the shoots, then pick or create any folder under `projects/video`, at any depth. That folder is the project. It can't be inside another project or contain one. The window shows the folders before anything is copied. New project folders, such as `music`, exist only on the Mac until they hold a file.
3. multflow copies the clips to the Mac, checks each one, then uploads them to the PC. You can edit and eject when the copy ends.
4. Keep the files on the card until you have a separate backup. multflow never erases a card.

multflow groups clips into shoots by each file's time. A pause of more than 4 hours starts a new one, and you can change that in **Settings → General**. Clips already in your projects are skipped. They are recognized by name, size and time, not by content.

If a drive isn't picked up as a camera, choose **Always detect** in **Settings → Cameras**.

### Or copy in Finder

Make a folder for the shoot directly inside `ResolveMedia/projects/video/`. Each folder there is one project. Give each card its own subfolder, because cameras reuse clip names. Copy the card there, verify the copy, and keep a second backup before you erase the card.

## 2. Edit

**Saving can change files on the PC.** In a project that is only on the PC, or a folder that isn't kept on the Mac, you are writing straight to the PC through the share. Replacing a file there replaces it on the PC.

1. Close the project on one computer before you open it on the other.
2. Import from `~/ResolveLocal/projects/video/`, not from the network share.
3. Choose **Playback → Proxy Handling → Prefer Proxies**. You can edit before the full-size files arrive.
4. Add music and effects by saving them inside `~/ResolveLocal`, in the project's folder or in `audio`. In a folder kept on the Mac, multflow uploads them and never replaces a different file on the PC. Editing a song after it uploaded is reported as a conflict, not synced.
5. Export with proxies turned off on the Deliver page.

## 3. Finish a project

Nothing is cleared until you say so.

1. Save and quit Resolve on the Mac. Keep the PC connected.
2. Open **Projects** from the menu bar panel. Choose **Finish** beside the project.
3. Check the size and file count, then confirm **Finish project**.

multflow checks the Mac copies against the PC with SHA-256 first. If a check fails, or files changed since you confirmed, nothing is cleared. If a file changes while the copies are being removed, it stops and says how much was already cleared. The PC keeps all originals and proxies.

## 4. Revisions

In **Projects**, open the **On your PC** tab and choose **Cache**. Full-size files start coming back. Do this before you import into a finished project again.

## If something looks wrong

- **PC not reachable:** check that the PC is on and both computers are on the private network.
- **A project is missing:** check the folder layout and give the sync a minute. It needs a video file to find a project.
- **A check failed while finishing:** if a file was renamed or replaced on the PC, keep the Mac copy until you have sorted out the difference.
- **Slow playback:** check the PXY badge, and that you imported from `~/ResolveLocal`.
