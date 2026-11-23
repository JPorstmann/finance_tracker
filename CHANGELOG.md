# Changelog

This project uses [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) as a lightweight format. Release dates and version numbers will be finalized after release-candidate testing.

## [Unreleased]

### Added
- Local finance dashboard for cash accounts and investment accounts
- Statement-specific PDF import, duplicate detection and import-error review
- Broker holdings, cash reconstruction, historical performance and allocation views
- Money-weighted return, income, fees and taxes
- Historical portfolio chart and configurable forecast horizons, including current-only view
- Scenario forecasts and saved forecast snapshots
- SQLite schema managed with Alembic, including Docker startup migrations
- Automated accounting, configuration, forecast and synthetic portfolio regression tests

### Improved
- Clean-install reproducibility and private configuration handling
- Docker build exclusions and repository privacy checks

### Known limitations
- Input formats are specific to supported providers and statement layouts
- Portfolio valuations depend on imported data and cached market prices
- Scenario forecasts are illustrative, not predictions

<!-- At release: move these notes to ## [1.0.0] - YYYY-MM-DD. -->
