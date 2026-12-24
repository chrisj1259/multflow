on run
    -- The background sync opens the app with a message to show.
    set messageText to do shell script "printf %s \"$FILEFLOW_NOTE\""
    if messageText is not "" then
        display notification messageText with title "FileFlow"
        delay 2 -- quitting at once can drop it
        return
    end if
    activate
    set logo to path to resource "applet.icns"
    set tool to "/usr/bin/python3 -I ~/.local/bin/resolve-proxy-sync.py "
    try
        set picked to choose from list {"Status", "Cache Project", "Finish Project"} with title "FileFlow" with prompt "Status shows what is ready. Cache Project brings full-size files to this Mac. Finish Project frees their space." default items {"Status"} OK button name "Continue"
        if picked is false then return
        set mode to item 1 of picked
        if mode is "Status" then
            display dialog (do shell script tool & "--status") buttons {"OK"} default button "OK" with title "FileFlow" with icon logo
            return
        end if
        if mode is "Finish Project" then
            set flag to "--active"
        else
            set flag to "--inactive"
        end if
        set listing to do shell script tool & flag
        if listing is "" then
            display alert "No matching projects" message "New projects appear after FileFlow syncs with the PC."
            return
        end if
        set choice to choose from list (paragraphs of listing) with title "FileFlow" with prompt "Select a project folder" OK button name "Continue"
        if choice is false then return
        set folderName to item 1 of choice
        set arg to quoted form of folderName
        if mode is "Finish Project" then
            set summaryText to do shell script tool & "--size " & arg
            display dialog folderName & return & return & summaryText & return & return & "Quit Resolve first. FileFlow will verify the originals on the PC, then clear the matching Mac copies. Windows originals and proxies stay in place. Verification may take several minutes." buttons {"Cancel", "Finish Project"} default button "Cancel" with title "FileFlow" with icon logo
            set resultText to do shell script tool & "--finish " & arg
        else
            set resultText to do shell script tool & "--resume " & arg
        end if
        display alert "FileFlow" message resultText
    on error errText number errNum
        if errNum is not -128 then display alert "FileFlow" message errText as warning
    end try
end run
