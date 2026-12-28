with builtins;
let
  lines = filter isString (split "\n" (readFile ../bol/config.py));
  matches = filter isList (map (match ''VERSION *= *"([^"]+)"'') lines);
in
assert length matches == 1;
head (head matches)
