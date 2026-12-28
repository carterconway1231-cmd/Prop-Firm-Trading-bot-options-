# looks

`access_log.csv` is written here by `python -m propbot validate`, `holdout` and `lifecycle`: one line for every look at a
reserved year (validation or holdout), with the calendar year it read. Commit it with your results. It used to be in `results/`, which git ignores, so the
count of earlier looks was lost with every fresh copy. Never delete a line: the count is what tells you a reserved year is used up.
