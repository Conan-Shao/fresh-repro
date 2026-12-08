# STAT tables at Version 1.0 cause varlib instancer to fail

While using a varLib.instancer script to generate instances across multiple fonts, I noticed that updateFontNames does not succeed if the STAT table uses version 1.0, because the ElidedFallbackNameID field is absent. 

I traced this problem back to names.py where
```
        if not all(getName(i, *platform) for i in (1, 2, elidedNameID)):
            # Since no family name and subfamily name records were found,
            # we cannot update this set of name Records.
            continue
```
In the absence of ElidedFallbackNameID, elidedNameID gets set to 30564, an ID that (naturally) does not exist in the font. Consequently, the condition above does not pass, preventing the font names from being updated. 

As a "fix" for this problem, I added a condition at line 205 to catch this unusual elidedNameID value and fall back to the subFamilyName of the font:

```
    axisValueNameIDs = [a.ValueNameID for a in axisValues]
    ribbiNameIDs = [n for n in axisValueNameIDs if _isRibbi(nametable, n)]
    nonRibbiNameIDs = [n for n in axisValueNameIDs if n not in ribbiNameIDs]
    elidedNameID = stat.ElidedFallbackNameID

    if elidedNameID == 30564:
        elidedNameID = 2

    elidedNameIsRibbi = _isRibbi(nametable, elidedNameID)
```

Applying this change allows the font instances to be exported with properly updated names for each instance. Even though Version 1.0 STAT tables are quite rare, the script should ideally include a check to prevent this issue.
