# /// script
# requires-python = ">=3.11"
# dependencies = []
#
# [tool.uvcron]
# schedule = "0 9 * * 1-5"
# timezone = "Europe/Lisbon"
# target = "local"
# timeout = 5
# ///
def main():
    print("hello from uvcron")


if __name__ == "__main__":
    main()
