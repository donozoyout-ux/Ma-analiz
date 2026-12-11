"""Build and verify the V6 score-only CC0 candidate package locally."""
from app.jobs.v6_r2_package_fix import build_package as create_cc0_package
from app.jobs.v6_r2_package_fix import main


if __name__ == "__main__":
    main()
