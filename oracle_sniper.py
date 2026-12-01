"""OCI Always Free A1 instance sniper. Region defaults to Hyderabad."""
import os, re, smtplib, sys, time
from email.message import EmailMessage
import oci

IN_GITHUB = os.environ.get("GITHUB_ACTIONS") == "true"
_REDACT_PATTERNS = [
    (re.compile(r"ocid1\.[A-Za-z0-9._-]+"), "ocid1.***"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "x.x.x.x"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "***@***"),
    (re.compile(r"\b[A-Za-z0-9]{4}:[A-Z]{2}-[A-Z]+-\d-(AD-\d)\b"), r"****:\1"),
    (re.compile(r"(?:[0-9a-f]{2}:){15}[0-9a-f]{2}", re.I), "**:**"),
    (re.compile(r"-----BEGIN[\s\S]*?-----END[^-]*-----"), "[private key]"),
    (re.compile(r"https?://\S+"), "[url]"),
]
def redact(value):
    value = str(value)
    for pattern, replacement in _REDACT_PATTERNS:
        value = pattern.sub(replacement, value)
    return value

def log(message): print(f"[{time.strftime('%H:%M:%S')}] {redact(message)}", flush=True)
def fail(message): log(f"ERROR: {message}"); sys.exit(1)
def mask(value):
    if IN_GITHUB and value: print(f"::add-mask::{value}", flush=True)
def env(name, default=None, required=False):
    value = os.environ.get(name, "").strip()
    if not value and required: fail(f"Missing required setting: {name}")
    return value or default
def parse_shapes(raw):
    try: shapes = [(float(a), float(b)) for a,b in (p.strip().split(":") for p in raw.split(",") if p.strip())]
    except ValueError: fail("SHAPE_CONFIGS must look like '2:12,1:6'")
    if not shapes: fail("SHAPE_CONFIGS is empty")
    return shapes

TENANCY = env("OCI_TENANCY_OCID", required=True)
OCI_CONFIG = {"user":env("OCI_USER_OCID", required=True), "tenancy":TENANCY,
              "fingerprint":env("OCI_FINGERPRINT", required=True),
              "key_content":env("OCI_PRIVATE_KEY", required=True),
              "region":env("OCI_REGION", "ap-hyderabad-1")}
if env("OCI_KEY_PASSPHRASE"): OCI_CONFIG["pass_phrase"] = env("OCI_KEY_PASSPHRASE")
COMPARTMENT = env("OCI_COMPARTMENT_OCID", TENANCY)
SSH_PUBLIC_KEY = env("SSH_PUBLIC_KEY", required=True)
if "PRIVATE KEY" in SSH_PUBLIC_KEY or not SSH_PUBLIC_KEY.startswith(("ssh-", "ecdsa-")):
    fail("SSH_PUBLIC_KEY must contain your .pub key, never your private key")
SUBNET_OCID, IMAGE_OCID = env("OCI_SUBNET_OCID"), env("OCI_IMAGE_OCID")
AVAILABILITY_DOMAIN = env("OCI_AVAILABILITY_DOMAIN")
SHAPE = env("SHAPE", "VM.Standard.A1.Flex")
SHAPE_CONFIGS = parse_shapes(env("SHAPE_CONFIGS", "2:12,1:6"))
IS_FLEX = SHAPE.endswith(".Flex")
if not IS_FLEX: SHAPE_CONFIGS = [(0,0)]
BOOT_VOLUME_GB = int(env("BOOT_VOLUME_GB", "100"))
DISPLAY_NAME = env("DISPLAY_NAME", "free-arm-server")
OS_NAME, OS_VERSION = env("OS_NAME", "Canonical Ubuntu"), env("OS_VERSION", "24.04")
RETRY_INTERVAL, RUN_MINUTES = int(env("RETRY_INTERVAL_SECONDS", "60")), float(env("RUN_MINUTES", "25"))
SMTP_HOST, SMTP_PORT = env("SMTP_HOST", "smtp.gmail.com"), int(env("SMTP_PORT", "465"))
SMTP_USER, SMTP_PASS = env("SMTP_USER"), env("SMTP_PASS")
EMAIL_TO = env("EMAIL_TO", SMTP_USER)
NO_RETRY = oci.retry.NoneRetryStrategy()

def set_github_output(key, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f: f.write(f"{key}={value}\n")
def send_email(subject, body):
    if not (SMTP_USER and SMTP_PASS and EMAIL_TO):
        log("Email not configured; skipping notification."); return
    msg = EmailMessage(); msg["Subject"] = subject; msg["From"] = SMTP_USER; msg["To"] = EMAIL_TO; msg.set_content(body)
    try:
        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30) as server:
                server.login(SMTP_USER, SMTP_PASS); server.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as server:
                server.starttls(); server.login(SMTP_USER, SMTP_PASS); server.send_message(msg)
        log("Email sent.")
    except Exception as exc: log(f"Email failed: {type(exc).__name__}: {exc}")
def is_capacity_error(err): return "capacity" in f"{err.code} {err.message}".lower()
def find_existing_instance(compute):
    items = oci.pagination.list_call_get_all_results(compute.list_instances, compartment_id=COMPARTMENT, display_name=DISPLAY_NAME).data
    return next((i for i in items if i.lifecycle_state not in ("TERMINATED", "TERMINATING")), None)
def pick_availability_domain(identity):
    if AVAILABILITY_DOMAIN: return AVAILABILITY_DOMAIN
    ads = identity.list_availability_domains(compartment_id=TENANCY).data
    if not ads: fail("No availability domains found; check region and credentials")
    mask(ads[0].name); return ads[0].name
def has_internet_route(network, route_table_id):
    try: rules = network.get_route_table(route_table_id).data.route_rules or []
    except oci.exceptions.ServiceError: return False
    return any(r.network_entity_id and r.network_entity_id.startswith("ocid1.internetgateway") and r.destination == "0.0.0.0/0" for r in rules)
def pick_subnet(network):
    if SUBNET_OCID: return SUBNET_OCID
    subnets = oci.pagination.list_call_get_all_results(network.list_subnets, compartment_id=COMPARTMENT, lifecycle_state="AVAILABLE").data
    usable = [s for s in subnets if not s.prohibit_public_ip_on_vnic and has_internet_route(network, s.route_table_id)]
    if not usable: fail("No internet-connected public subnet found. Create a VCN with Internet Connectivity in Hyderabad.")
    log(f"Internet-connected public subnet found ({len(usable)} available; using first)"); return usable[0].id
def pick_image(compute):
    if IMAGE_OCID: return IMAGE_OCID
    images = compute.list_images(compartment_id=COMPARTMENT, operating_system=OS_NAME,
        operating_system_version=OS_VERSION, shape=SHAPE, sort_by="TIMECREATED", sort_order="DESC").data
    preferred = [i for i in images if "minimal" not in i.display_name.lower() and "gpu" not in i.display_name.lower()]
    chosen = (preferred or images or [None])[0]
    if chosen is None: fail(f"No image found for {OS_NAME} {OS_VERSION} on {SHAPE}; set OCI_IMAGE_OCID")
    log(f"Using image: {chosen.display_name}"); return chosen.id
def public_ip_of(compute, network, instance_id):
    for att in compute.list_vnic_attachments(compartment_id=COMPARTMENT, instance_id=instance_id).data:
        if att.lifecycle_state == "ATTACHED":
            vnic = network.get_vnic(att.vnic_id).data
            if vnic.public_ip: return vnic.public_ip
    return None
def wait_until_running(compute, instance_id, timeout=600):
    end, state = time.time()+timeout, None
    while time.time() < end:
        state = compute.get_instance(instance_id).data.lifecycle_state
        if state in ("RUNNING", "TERMINATED", "TERMINATING"): return state
        time.sleep(10)
    return state

def run():
    identity, compute, network = oci.identity.IdentityClient(OCI_CONFIG), oci.core.ComputeClient(OCI_CONFIG), oci.core.VirtualNetworkClient(OCI_CONFIG)
    if find_existing_instance(compute): log("Instance already exists. Nothing to do."); set_github_output("done", "true"); return
    ad, subnet_id, image_id = pick_availability_domain(identity), pick_subnet(network), pick_image(compute)
    sizes = ", ".join(f"{o:g} OCPU/{m:g} GB" for o,m in SHAPE_CONFIGS) if IS_FLEX else "fixed size"
    log(f"Region {OCI_CONFIG['region']} | {SHAPE} | trying: {sizes}")
    deadline, attempt = time.time()+RUN_MINUTES*60, 0
    while True:
        attempt += 1; wait, limit_hits = RETRY_INTERVAL, 0
        for ocpus, mem in SHAPE_CONFIGS:
            size = f"{ocpus:g} OCPU/{mem:g} GB" if IS_FLEX else "fixed size"
            details = oci.core.models.LaunchInstanceDetails(
                compartment_id=COMPARTMENT, availability_domain=ad, display_name=DISPLAY_NAME, shape=SHAPE,
                shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(ocpus=ocpus, memory_in_gbs=mem) if IS_FLEX else None,
                source_details=oci.core.models.InstanceSourceViaImageDetails(image_id=image_id, boot_volume_size_in_gbs=BOOT_VOLUME_GB),
                create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=subnet_id, assign_public_ip=True),
                metadata={"ssh_authorized_keys":SSH_PUBLIC_KEY})
            try: inst = compute.launch_instance(details, retry_strategy=NO_RETRY).data
            except oci.exceptions.ServiceError as err:
                if is_capacity_error(err): log(f"#{attempt} {size}: out of capacity"); time.sleep(3); continue
                if err.status == 429: log(f"#{attempt} rate limited (429); backing off"); wait = RETRY_INTERVAL*3; break
                if err.code == "LimitExceeded" or "limit" in (err.message or "").lower():
                    limit_hits += 1; log(f"#{attempt} {size}: service limit exceeded")
                    if limit_hits == len(SHAPE_CONFIGS):
                        send_email("OCI sniper stopped: limit exceeded", "Every configured size was refused with a limit error. Check your OCI quota and existing instances.")
                        set_github_output("done", "true"); return
                    continue
                raise
            mask(inst.id); log(f"Launch accepted with {size}; waiting for RUNNING")
            state = wait_until_running(compute, inst.id)
            if state in ("TERMINATED", "TERMINATING"): log(f"Instance went to {state}; retrying"); continue
            ip = public_ip_of(compute, network, inst.id); mask(ip)
            ip_text = ip or "(not assigned yet; check OCI Console)"
            log(f"SUCCESS: instance is {state}. Details sent by email (not logged).")
            send_email("OCI instance created", f"Your Oracle Cloud instance is ready.\n\nName: {DISPLAY_NAME}\nShape: {SHAPE} ({size})\nRegion: {OCI_CONFIG['region']}\nState: {state}\nPublic IP: {ip_text}\nOCID: {inst.id}\n\nConnect: ssh -i <your-private-key> ubuntu@{ip_text}\n")
            set_github_output("done", "true"); return
        if time.time()+wait > deadline: log(f"No capacity this run ({attempt} attempt(s)); scheduled run will retry"); return
        time.sleep(wait)
def main():
    try: run()
    except oci.exceptions.ServiceError as err: fail(f"HTTP {err.status} {err.code}: {redact(err.message)}")
    except oci.exceptions.InvalidConfig as err:
        fields = err.args[0] if err.args and isinstance(err.args[0], dict) else {}; fail(f"Invalid OCI config; check: {', '.join(fields) or 'unknown'}")
    except Exception as err: fail(f"{type(err).__name__}: {redact(err)}")
if __name__ == "__main__": main()
