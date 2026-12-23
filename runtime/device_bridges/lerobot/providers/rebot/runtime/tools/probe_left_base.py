"""Retired physical probe: its one-shot lifecycle had no persistent hold owner."""
def main():
    raise SystemExit("This physical probe is retired. It must not enable motors and then exit without a continuing hold controller. No motor commands sent.")
if __name__=='__main__':main()
