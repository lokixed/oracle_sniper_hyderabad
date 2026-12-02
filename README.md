# OCI Free ARM Instance Sniper — Hyderabad

A Hyderabad-configured copy of [oracle_sniper](https://github.com/MuhammadAhmadRaza087/oracle_sniper). It retries OCI A1 Flex instance creation and can email the result.

## Region configuration

The GitHub Actions workflow explicitly sets `OCI_REGION=ap-hyderabad-1`. The Python script also defaults to `ap-hyderabad-1` when run locally. Change both only if you intentionally want another OCI home region.

## Defaults

- Region: `ap-hyderabad-1` (India South / Hyderabad)
- Shape: `VM.Standard.A1.Flex`
- Size: `2 OCPU / 8 GB` (only this size is tried; set `SHAPE_CONFIGS` to change it)
- Ubuntu: 24.04 ARM
- Boot volume: 100 GB
- Retry interval: 60 seconds
- Per-run retry window: 25 minutes

## GitHub setup

1. Create your own GitHub repository and upload these files.
2. In OCI Console, create an API signing key and note user OCID, tenancy OCID and fingerprint.
3. Ensure your OCI user has the required IAM permissions to inspect networking/images and launch instances in your chosen compartment.
4. Create a VCN with Internet Connectivity in Hyderabad. The script auto-selects an available public subnet with an internet-gateway route.
5. Generate an SSH key pair: `ssh-keygen -t rsa -b 4096 -f oci_ssh`. Store the **contents of `oci_ssh.pub`** as a secret; keep `oci_ssh` private and off GitHub.
6. Add these repository Actions secrets: `OCI_USER_OCID`, `OCI_TENANCY_OCID`, `OCI_FINGERPRINT`, `OCI_PRIVATE_KEY` (full PEM contents), and `SSH_PUBLIC_KEY`.
7. Optional email secrets: `SMTP_USER`, `SMTP_PASS`, `EMAIL_TO`. For Gmail, use an app password.
8. Optional secrets: `OCI_KEY_PASSPHRASE`, `OCI_COMPARTMENT_OCID`, `OCI_SUBNET_OCID`, `OCI_IMAGE_OCID`, `OCI_AVAILABILITY_DOMAIN`.
9. Enable GitHub Actions and run **OCI A1 Sniper** manually once to validate configuration.

Optional Actions variables: `SHAPE`, `SHAPE_CONFIGS`, `BOOT_VOLUME_GB`, `DISPLAY_NAME`, `RUN_MINUTES`, `RETRY_INTERVAL_SECONDS`. Defaults are defined in the Python script.

## Run locally

Install dependencies with `python -m pip install -r requirements.txt`, then set the same OCI and SSH environment variables before running `python oracle_sniper.py`. On PowerShell, set variables with `$env:NAME = 'value'`.

## Important safety notes

- This program creates real OCI resources and requests a public IP. Verify your Always Free quota, boot-volume usage and billing settings before running it.
- Always Free eligibility and capacity are determined by Oracle; this tool cannot guarantee a free instance or successful provisioning.
- Never commit API private keys, SSH private keys, `.env` files or account identifiers.
- Public repository Actions logs are public. Keep credentials in GitHub **Secrets**, not Variables.
- The workflow needs `actions: write` permission so it can disable itself after success. Review this permission before enabling it.
- Inspect the source and workflow before supplying OCI credentials. Use least-privilege IAM policies.
