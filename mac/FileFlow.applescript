on run
    set tool to "/usr/bin/python3 -I ~/.local/bin/resolve-proxy-sync.py "
    try
        set mode to button returned of (display dialog "Finish a project to free space on this Mac. Choose Cache Project to bring back full-resolution copies for revisions." buttons {"Cancel", "Cache Project", "Finish Project"} default button "Cache Project" with title "FileFlow")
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
            display dialog folderName & return & return & summaryText & return & return & "Quit Resolve first. FileFlow will verify the originals on the PC, then clear the matching Mac copies. Windows originals and proxies stay in place. Verification may take several minutes." buttons {"Cancel", "Finish Project"} default button "Cancel" with title "FileFlow"
            set resultText to do shell script tool & "--finish " & arg
        else
            set resultText to do shell script tool & "--resume " & arg
        end if
        display alert "FileFlow" message resultText
    on error errText number errNum
        if errNum is not -128 then display alert "FileFlow" message errText as warning
    end try
end run
