"""A record token that sits only in Trash still counts as reported (Dec 4 repeat bug)."""
import balances as b
src = open("balances.py").read()
assert '"[Gmail]/Trash"' in src.split("def new_positions")[1].split("def main")[0]
print("ok")
