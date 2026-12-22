"""Build the technical report (Word .docx) from the repository and the recorded results.

    python3 docs/report/build_report.py [OUT.docx]

Everything quoted in the report (Jenkinsfile, Dockerfiles, manifests, Prometheus config)
is read from the repository at build time, and the result tables and charts are built from
the CSV/TXT files the pipeline writes, so the report always matches the code.

  REPORTS_DIR      results to use (default: reports/ - or a Jenkins "reports" artifact)
  SCREENSHOT_DIRS  screenshot folders, searched in order (default docs/screenshots/aws:docs/screenshots/local)
  STUDENT_NAME, STUDENT_ID  title-page details (left blank when not set)
"""
import csv
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from docx import Document  # noqa: E402
from docx.enum.section import WD_ORIENT  # noqa: E402,F401
from docx.enum.table import WD_TABLE_ALIGNMENT  # noqa: E402
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK  # noqa: E402
from docx.oxml import OxmlElement  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.shared import Cm, Pt, RGBColor  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REPORTS = Path(os.environ.get("REPORTS_DIR", ROOT / "reports"))
SHOT_DIRS = [ROOT / p for p in os.environ.get("SCREENSHOT_DIRS", "docs/screenshots/aws:docs/screenshots/local").split(":")]
EVIDENCE = ROOT / "docs" / "evidence"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "BookVerse_DevOps_Report.docx"
GITHUB = "https://github.com/SananAbid/bookstore-devops"
DOCKERHUB_USER = os.environ.get("DOCKERHUB_USER", "sananabid3")
TMP = Path(tempfile.mkdtemp(prefix="report-"))

ACCENT = RGBColor(0x1F, 0x4E, 0x79)
missing_shots, fig_no, tab_no = [], [0], [0]

# ----------------------------------------------------------------------------- helpers
doc = Document()
sec = doc.sections[0]
sec.page_width, sec.page_height = Cm(21), Cm(29.7)
for side in ("left_margin", "right_margin"):
    setattr(sec, side, Cm(2.2))
sec.top_margin = sec.bottom_margin = Cm(2.0)
TEXT_WIDTH = Cm(21 - 4.4)

st = doc.styles
st["Normal"].font.name = "Calibri"
st["Normal"].font.size = Pt(11)
st["Normal"].paragraph_format.space_after = Pt(6)
st["Normal"].paragraph_format.line_spacing = 1.1
for name, size in (("Title", 26), ("Heading 1", 16), ("Heading 2", 13), ("Heading 3", 11.5)):
    s = st[name]
    s.font.name = "Calibri"
    s.font.size = Pt(size)
    s.font.bold = True
    s.font.color.rgb = ACCENT
    s.paragraph_format.keep_with_next = True
    s.paragraph_format.space_before = Pt(14 if name == "Heading 1" else 10)
    s.paragraph_format.space_after = Pt(6)
    rpr = s.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(a), "Calibri")
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
        fonts.attrib.pop(qn(a), None)

code_style = st.add_style("CodeBlock", 1)
code_style.base_style = st["Normal"]
code_style.font.name = "Consolas"
code_style.font.size = Pt(7.5)
code_style.paragraph_format.space_after = Pt(0)
code_style.paragraph_format.line_spacing = 1.0
code_style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), "Consolas")

caption_style = st["Caption"]
caption_style.font.size = Pt(9)
caption_style.font.italic = True
caption_style.font.color.rgb = RGBColor(0x40, 0x40, 0x40)


def shade(cell, hex_fill):
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tcpr.append(shd)


def para_border(p, fill="F3F5F8"):
    ppr = p._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    ppr.append(shd)


def h1(t):
    doc.add_heading(t, 1)


def h2(t):
    doc.add_heading(t, 2)


def h3(t):
    doc.add_heading(t, 3)


def P(text, bold_lead=None):
    p = doc.add_paragraph()
    if bold_lead:
        p.add_run(bold_lead).bold = True
    add_inline(p, text)
    return p


def add_inline(p, text):
    """`code` spans become monospace runs."""
    for i, part in enumerate(re.split(r"`([^`]+)`", text)):
        if not part:
            continue
        r = p.add_run(part)
        if i % 2:
            r.font.name = "Consolas"
            r.font.size = Pt(9.5)


def bullets(items, style="List Bullet"):
    for it in items:
        p = doc.add_paragraph(style=style)
        if isinstance(it, tuple):
            p.add_run(it[0]).bold = True
            add_inline(p, it[1])
        else:
            add_inline(p, it)
        p.paragraph_format.space_after = Pt(2)


def caption(kind, text):
    counter = fig_no if kind == "Figure" else tab_no
    counter[0] += 1
    p = doc.add_paragraph(f"{kind} {counter[0]}: {text}", style="Caption")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if kind == "Table":
        p.paragraph_format.keep_with_next = True
    return p


def table(header, rows, widths=None, cap=None, font=9):
    if cap:
        caption("Table", cap)
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        r = c.paragraphs[0].add_run(str(h))
        r.bold = True
        r.font.size = Pt(font)
        r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        shade(c, "1F4E79")
    for ri, row in enumerate(rows):
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            add_inline(cells[i].paragraphs[0], str(v))
            for r in cells[i].paragraphs[0].runs:
                r.font.size = Pt(font)
            if ri % 2:
                shade(cells[i], "EAF0F7")
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    for row in t.rows:
        for c in row.cells:
            for p in c.paragraphs:
                p.paragraph_format.space_after = Pt(1)
    if not any(header):  # key/value table: drop the empty header row
        t._tbl.remove(t.rows[0]._tr)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


def code(text, title=None, max_lines=None):
    lines = text.rstrip("\n").split("\n")
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... ({len(text.splitlines()) - max_lines} more lines, see the repository)"]
    if title:
        tp = doc.add_paragraph()
        r = tp.add_run(title)
        r.bold = True
        r.font.size = Pt(9)
        tp.paragraph_format.space_after = Pt(1)
        tp.paragraph_format.keep_with_next = True
    for i, ln in enumerate(lines):
        p = doc.add_paragraph(style="CodeBlock")
        p.add_run(ln.replace("\t", "    ") or " ")
        para_border(p)
        if len(lines) < 40 and i < len(lines) - 1:
            p.paragraph_format.keep_with_next = True
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def src(rel, **kw):
    code((ROOT / rel).read_text(), title=rel, **kw)


def shot(name, cap, width_cm=16.0):
    for d in SHOT_DIRS:
        f = d / f"{name}.png"
        if f.exists():
            image(f, cap, width_cm)
            return True
    missing_shots.append(name)
    t = doc.add_table(rows=1, cols=1)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    c = t.rows[0].cells[0]
    c.width = Cm(width_cm)
    c.text = ""
    para = c.paragraphs[0]
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    para.paragraph_format.space_before = Pt(28)
    para.paragraph_format.space_after = Pt(28)
    run = para.add_run(f"[Screenshot to be added: {cap}]")
    run.italic = True
    run.font.color.rgb = RGBColor(0x80, 0x80, 0x80)
    shade(c, "F7F7F7")
    caption("Figure", cap)
    return False


def image(path, cap, width_cm=16.0):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    p.add_run().add_picture(str(path), width=Cm(width_cm))
    caption("Figure", cap)


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def txt(path):
    p = Path(path)
    return p.read_text().strip() if p.exists() else ""


def page_break():
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


# ----------------------------------------------------------------------------- data
load_summary = []
summary_md = REPORTS / "load" / "summary.md"
if summary_md.exists():
    rows = [ln.strip().strip("|").split("|") for ln in summary_md.read_text().splitlines() if ln.startswith("|")]
    head = [c.strip() for c in rows[0]]
    load_summary = [dict(zip(head, [c.strip() for c in r])) for r in rows[2:]]
hpa_rows = read_csv(REPORTS / "hpa" / "hpa-timeline.csv") if (REPORTS / "hpa" / "hpa-timeline.csv").exists() else []
replicas_csv = REPORTS / "load" / "replicas.csv"


def chart_hpa(rows, out, title):
    t = [int(r["elapsed_s"]) for r in rows]
    cpu = [int(r["cpu_utilisation_pct"] or 0) for r in rows]
    cur = [int(r["current_replicas"]) for r in rows]
    gen = [int(r["load_generators"]) for r in rows]
    fig, ax1 = plt.subplots(figsize=(9, 3.8), dpi=150)
    ax1.plot(t, cpu, color="#C0504D", lw=2, label="CPU utilisation (% of request)")
    ax1.axhline(50, color="#C0504D", ls="--", lw=1, alpha=.6, label="HPA target 50 %")
    ax1.set_xlabel("elapsed time (s)")
    ax1.set_ylabel("CPU % of request", color="#C0504D")
    ax2 = ax1.twinx()
    ax2.step(t, cur, where="post", color="#1F4E79", lw=2.2, label="catalog-service replicas")
    ax2.step(t, gen, where="post", color="#9BBB59", lw=1.5, ls=":", label="load-generator pods")
    ax2.set_ylabel("pods", color="#1F4E79")
    ax2.set_ylim(0, max(cur + gen) + 1)
    h1_, l1 = ax1.get_legend_handles_labels()
    h2_, l2 = ax2.get_legend_handles_labels()
    ax1.legend(h1_ + h2_, l1 + l2, loc="upper left", fontsize=8, frameon=False)
    ax1.set_title(title, fontsize=10)
    ax1.grid(alpha=.25)
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)


def chart_load(rows, out):
    names = [r["Phase"] for r in rows]
    x = range(len(names))
    fig, ax = plt.subplots(figsize=(9, 3.6), dpi=150)
    w = .26
    for k, (col, colr) in enumerate((("Avg ms", "#9BBB59"), ("p95 ms", "#1F4E79"), ("p99 ms", "#C0504D"))):
        vals = [float(r[col]) for r in rows]
        bars = ax.bar([i + (k - 1) * w for i in x], vals, w, label=col.replace(" ms", ""), color=colr)
        ax.bar_label(bars, fontsize=7, padding=1)
    ax.set_xticks(list(x), names, fontsize=8)
    ax.set_ylabel("response time (ms)")
    ax.set_title("Locust: response time per workload phase", fontsize=10)
    ax.legend(fontsize=8, frameon=False)
    ax.grid(axis="y", alpha=.25)
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)


# ============================================================================= TITLE
t = doc.add_paragraph(style="Title")
t.add_run("Automated, Scalable and Resilient Deployment and Monitoring of a Microservices Application")
t.alignment = WD_ALIGN_PARAGRAPH.CENTER
p = doc.add_paragraph()
p.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = p.add_run("DevOps Lab Final Project: BookVerse Bookstore")
r.font.size = Pt(13)
r.font.color.rgb = ACCENT
doc.add_paragraph()
table(["", ""], [
    ["Student", os.environ.get("STUDENT_NAME", "Muhammad Sanan Abid")],
    ["Registration no.", os.environ.get("STUDENT_ID", "FA23-BSE-074")],
    ["Course", "DevOps (Lab)"],
    ["GitHub", GITHUB],
    ["DockerHub", f"{DOCKERHUB_USER}/bookstore-catalog, {DOCKERHUB_USER}/bookstore-orders, {DOCKERHUB_USER}/bookstore-frontend"],
    ["Date", date.today().strftime("%d %B %Y")],
], widths=[4, 12.6], font=10)

h2("Summary")
P("For this project I used a small bookstore application called BookVerse. It has three Python "
  "microservices (frontend, catalog-service and order-service) and a PostgreSQL database. A Jenkins pipeline "
  "is started by a GitHub webhook on every push. It builds and unit tests each service inside Docker "
  "containers, builds the Docker images and pushes them to DockerHub, runs Selenium tests against the new "
  "images, and then deploys them to a Minikube cluster. On Kubernetes I set up a PersistentVolume for the "
  "database, an HPA for catalog-service, rolling updates and pod recovery, and the pipeline tests each of "
  "these automatically. Prometheus and Grafana are used for monitoring and Locust for the load tests. The "
  "last stage waits for a while and then removes everything.")
P("Jenkins is meant to run on an AWS EC2 instance that is created and configured by scripts in the "
  "repository, and the Jenkins setup itself is defined as code (JCasC). Section 2 describes this setup.")

h2("Contents")
for i, s in enumerate([
    "Application and architecture", "Infrastructure and tools", "Jenkins pipeline",
    "Implementation of each stage", "Dockerfiles", "Kubernetes deployment",
    "Monitoring with Prometheus and Grafana", "Experiments and results",
    "Problems faced and how I fixed them", "Cleanup", "Links", "Appendix"], 1):
    doc.add_paragraph(f"{i}. {s}").paragraph_format.space_after = Pt(1)
page_break()

# ============================================================================= 1 APP
h1("1. Application and architecture")
P("BookVerse is a simple online bookstore written in Python 3.12 using Flask and gunicorn. A user can see "
  "the list of books, open a book page that also shows recommendations, and place an order. There is also a "
  "page to add new books and a status page that shows if each service is up. The three services talk to "
  "each other over HTTP and use one PostgreSQL server, with each service using its own table.")
table(["Service", "Port", "What it does", "Talks to"], [
    ["frontend", "5000", "Web pages (Flask templates). Gets data from the other two services. Status page.", "catalog-service, order-service"],
    ["catalog-service", "5001", "Books, prices and stock. `POST /books/<id>/reserve` reduces the stock in one transaction. The recommendations endpoint does some CPU work, which I used to test the HPA.", "postgres (`books`)"],
    ["order-service", "5002", "Places orders. Gets the price from catalog-service, reserves stock there, then saves the order.", "catalog-service, postgres (`orders`)"],
    ["postgres", "5432", "Database, stored on a PersistentVolume", "-"],
], widths=[3, 1.3, 8.2, 4.1], cap="Services in the application")
P("Each service has `/health` for the liveness probe, `/ready` for the readiness probe (this one also "
  "checks the database connection) and `/metrics` for Prometheus. The metrics include request counts and "
  "response time histograms per endpoint and status code. Settings are passed as environment variables, "
  "which come from a ConfigMap and a Secret in Kubernetes.")
code("""                        +----------------------- Minikube, namespace "bookstore" ------------------------+
 Browser / Selenium /   |                                                                                  |
 Locust ---> NodePort   |  frontend (x2) ----HTTP----> catalog-service (HPA, 2 to 5 pods) ----+            |
            :30080 ---->|      |                              ^   price + reserve stock       |            |
                        |      +-----HTTP----> order-service (x2) ---------------------------+-> postgres  |
                        |                                                                       (PVC/PV)   |
                        |  Prometheus (:30090) scrapes /metrics of every pod, Grafana (:30030) shows it    |
                        |  kube-state-metrics, cAdvisor and metrics-server provide cluster metrics         |
                        +----------------------------------------------------------------------------------+""",
     title="Architecture")
caption("Figure", "Architecture of BookVerse on Kubernetes")
P("When an order is placed, the frontend sends it to order-service. order-service asks catalog-service for "
  "the price and to reserve the stock, then saves the order in PostgreSQL. If there is not enough stock, "
  "catalog-service returns HTTP 409, and the frontend shows an error. One of the Selenium tests checks this case.")

# ============================================================================= 2 INFRA
h1("2. Infrastructure and tools")
h2("2.1 AWS EC2 setup")
P("Jenkins, Docker and Minikube are hosted on one AWS EC2 instance running Ubuntu 24.04 in us-east-1. "
  "I scripted the whole setup in `infra/aws/` instead of clicking through the console, so it can be "
  "repeated and so it stays inside the AWS account limits that other students ran into.")
table(["Script", "What it does"], [
    ["`preflight.sh`", "Checks the credentials, the account plan and remaining free credits, which instance types the account may launch, and the On-Demand vCPU quota (L-1216C47A) against running instances. Picks the first type that fits from m7i-flex.large, t3.large, c7i-flex.large, t3.medium, t3.small."],
    ["`provision.sh`", "Creates the key pair, a security group (SSH and port 8080 only from my IP, plus GitHub's webhook IP ranges on 8080) and the instance with a 30 GB gp3 disk. Adds a CloudWatch alarm that stops the instance after 60 idle minutes. Copies the setup files and secrets over SSH and runs `remote-setup.sh`."],
    ["`remote-setup.sh`", "Installs Java 21, Docker, kubectl, Minikube, Chrome, Jenkins LTS and the plugins in `plugins.txt`, loads `casc.yaml`, logs Docker in to DockerHub and starts Minikube with metrics-server as a systemd service."],
    ["`webhook.sh`", "Creates or updates the GitHub push webhook to `http://<public-ip>:8080/github-webhook/` through the GitHub API."],
    ["`start.sh`, `stop.sh`, `status.sh`, `tunnel.sh`, `destroy.sh`", "Day to day use. No Elastic IP is used (it bills while stopped), so `start.sh` updates the firewall and webhook for the new IP. `tunnel.sh` forwards the app, Grafana and Prometheus NodePorts over SSH."],
], widths=[4.2, 12.4], cap="EC2 provisioning scripts", font=8.5)
P("Jenkins itself is configured as code with `infra/aws/jenkins/casc.yaml`. That file creates the admin "
  "user, the `dockerhub-credentials` credential, the `DOCKERHUB_USER` global variable and the "
  "`bookstore-pipeline` job, which reads the `Jenkinsfile` from GitHub and has the GitHub push trigger. "
  "Secrets (the DockerHub token and the generated passwords) are sent to the instance over SSH and are "
  "never committed to git.")
shot("ec2-instance", "EC2 instance running Jenkins, Docker and Minikube")
h2("2.2 Tools")
table(["Part", "Used", "Purpose"], [
    ["Cloud", "AWS EC2, Ubuntu 24.04, 30 GB gp3", "Jenkins host"],
    ["CI/CD", "Jenkins LTS with Git, Pipeline, Docker Pipeline, GitHub, JUnit, HTML Publisher, Stage View plugins", "Pipeline, configured with JCasC"],
    ["Source control", "GitHub with a push webhook", "Starts the pipeline on every push"],
    ["Containers", "Docker Engine, DockerHub", "Build agents, images, functional test stack"],
    ["Kubernetes", "Minikube (docker driver) with metrics-server", "Application deployment, HPA"],
    ["Monitoring", "Prometheus, kube-state-metrics, cAdvisor, Grafana", "Metrics and dashboards"],
    ["Testing", "pytest with coverage, Selenium WebDriver (headless Chrome), Locust", "Unit, functional and load tests"],
], widths=[3, 7.6, 6], cap="Tools used", font=8.5)
h2("2.3 Note on the AWS account")
P("My AWS account is a Free plan \"Proof of Concept\" project account inside an AWS Organization. When I "
  "first ran the scripts, its service control policy refused all EC2 calls and also Lightsail instance "
  "creation (output in `docs/evidence/aws-scp-denied.txt`). While that is being sorted out, I ran the same "
  "Jenkins configuration (the same `casc.yaml` and `plugins.txt`) on my laptop with `infra/local/jenkins.sh`, "
  "using a Cloudflare tunnel so the GitHub webhook can still reach it. The pipeline is the same on both hosts.")
shot("jenkins-home", "Jenkins dashboard with the bookstore-pipeline job created by JCasC")

# ============================================================================= 3 PIPELINE
h1("3. Jenkins pipeline")
P("The pipeline is a declarative `Jenkinsfile` with eight main stages. In a declarative pipeline, if a "
  "stage fails, the stages after it are skipped, so a failed build or failed test stops the images from "
  "being built or deployed. The `post` sections still publish the test reports and can clean up after a "
  "failure. The full file is in Appendix A.")
table(["#", "Stage", "What it does", "Result / gate"], [
    ["1", "Code Fetch", "Checks out the repo (the job is started by `githubPush()`). Prints the repository URL, branch, commit, author, what triggered the build, the last commits and `git status`.", "Build description shows branch, commit and image tag"],
    ["2", "Code Build", "Builds the three services in parallel, each inside a `python:3.12-slim` container: makes a venv, installs requirements, compiles and imports the app (`scripts/ci-build.sh`).", "Stops the pipeline on failure"],
    ["3", "Unit Tests", "Runs pytest with coverage for each service inside Docker (`scripts/ci-test.sh`).", "JUnit and coverage reports published, stops on failure"],
    ["4", "Docker Images", "Builds each image with `docker.build` (Docker Pipeline plugin), tags it `build-N`, the short commit id and `latest`, and pushes it to DockerHub with `docker.withRegistry`.", "Images on DockerHub"],
    ["5", "Functional Tests (Selenium)", "Starts the new images and PostgreSQL with docker compose and runs 8 Selenium tests in headless Chrome.", "JUnit and HTML report, screenshots of failures, stops on failure"],
    ["6", "Kubernetes Deployment", "Deploys the previous release to Minikube, then does a rolling update to this build, the fault tolerance test, the HPA test, and checks that every Deployment runs the new tag.", "Results saved in `reports/`"],
    ["7", "Monitoring", "Deploys Prometheus, kube-state-metrics and Grafana, then runs the Locust load tests.", "Locust reports published"],
    ["8", "Cleanup", "Prints the URLs, waits `CLEANUP_DELAY_MINUTES` (default 10), then deletes the Kubernetes resources, monitoring, containers and images.", "Clean machine"],
], widths=[0.7, 2.8, 8.8, 4.3], cap="Pipeline stages", font=8.5)
P("The job has these parameters: `RUN_DEMOS`, `RUN_LOAD_TESTS`, `CLEANUP_DELAY_MINUTES`, `SKIP_CLEANUP` "
  "(to keep everything running for screenshots) and `CLEANUP_ON_FAILURE`. I also turned on timestamps, a "
  "120 minute timeout and `disableConcurrentBuilds()`, because there is only one Minikube cluster.")
shot("jenkins-stage-view", "Stage view of a pipeline run started by the GitHub webhook")
shot("jenkins-pipeline-graph", "Pipeline graph with the parallel build and test branches")

# ============================================================================= 4 IMPLEMENTATION
h1("4. Implementation of each stage")
h2("4.1 Code fetch and webhook")
P("The code is in a public GitHub repository on the `main` branch. The repository has a webhook for `push` "
  "events that points to `/github-webhook/` on Jenkins, which is the Cloudflare tunnel URL in my setup. "
  "When I push a commit, GitHub calls this URL and the GitHub plugin starts `bookstore-pipeline`. The tunnel "
  "URL changes when the tunnel restarts, so `infra/local/jenkins.sh` updates the webhook through the GitHub "
  "API every time it starts. `infra/aws/start.sh` does the same for EC2, where the public IP changes on every restart.")
shot("github-repo", "GitHub repository with the source code")
shot("github-webhook", "GitHub webhook settings with a successful delivery to Jenkins")
shot("jenkins-console-fetch", "Console output of the Code Fetch stage")
h2("4.2 Build using Docker as the build agent")
P("Each service is built in a new `python:3.12-slim` container, so it only gets the packages listed in its "
  "`requirements.txt` and nothing from the Jenkins machine. If a package is missing or the code has a syntax "
  "error, that branch fails and the later stages are skipped.")
h2("4.3 Unit tests")
unit = []
for svc in ("catalog-service", "order-service", "frontend"):
    j = ROOT / "services" / svc / "reports" / "unit-junit.xml"
    if j.exists():
        m = dict(re.findall(r'(tests|failures|errors)="(\d+)"', re.search(r"<testsuite [^>]*", j.read_text()).group(0)))
        unit.append([svc, m.get("tests"), m.get("failures"), m.get("errors")])
P("The unit tests use pytest with an in-memory SQLite database, and calls to other services are mocked. "
  "They test the API endpoints, stock reservation (including when there is not enough stock), order "
  "validation, errors coming back from other services, and the metrics endpoint. Jenkins shows the JUnit "
  "results and the HTML coverage report for each service.")
if unit:
    table(["Service", "Tests", "Failures", "Errors"], unit, widths=[5, 2.5, 2.5, 2.5], cap="Unit test results")
shot("jenkins-test-results", "Test results in Jenkins")
h2("4.4 Docker images")
P(f"Each image gets three tags: `build-N` (the Jenkins build number, used by Kubernetes), the short commit "
  f"id, and `latest`. They are pushed to DockerHub under `{DOCKERHUB_USER}`. The Kubernetes files use "
  "placeholders like `${DOCKERHUB_USER}/bookstore-catalog:${IMAGE_TAG}`, and `deploy-k8s.sh` fills in the "
  "tag of the current build. The Verify Release step fails if any Deployment is running a different tag.")
shot("dockerhub-repos", "The three image repositories on DockerHub")
h2("4.5 Selenium functional tests")
P("`scripts/run-functional-tests.sh` starts PostgreSQL and the three new images with docker compose, waits "
  "until they are ready, and then runs `tests/functional/test_bookstore_ui.py` in headless Chrome inside a "
  "container. In `conftest.py` I added a pytest hook that takes a screenshot when a test fails and adds it "
  "to the HTML report. Jenkins archives the screenshots and the docker compose logs.")
table(["Test", "What it checks"], [
    ["test_homepage_lists_catalog", "Home page loads and shows books with price and stock"],
    ["test_navigation_links", "Links between catalogue, orders, add book and status pages work"],
    ["test_book_detail_shows_recommendations", "Book page shows recommendations from catalog-service"],
    ["test_place_order_end_to_end", "Placing an order goes through order-service and catalog-service, the order is listed and stock goes down"],
    ["test_order_rejected_when_stock_insufficient", "Ordering more than the stock shows the error from catalog-service"],
    ["test_add_new_book", "A new book added through the form appears in the catalogue"],
    ["test_add_book_validation_error", "Wrong input in the form shows a validation message"],
    ["test_service_status_page", "Status page shows all services as up"],
], widths=[6.3, 10.3], cap="Selenium test cases", font=8.5)
fail_png = EVIDENCE / "local" / "functional" / "test_demo_failure_captures_screenshot.png"
P("To check that the failure screenshots work, I ran one test that fails on purpose (it is not part of "
  "the pipeline). The screenshot below was taken automatically when it failed.")
if fail_png.exists():
    image(fail_png, "Screenshot saved automatically for a failed Selenium test", 12)
shot("jenkins-selenium-report", "Selenium report published in Jenkins")
shot("app-home", "BookVerse home page running on Kubernetes")

# ============================================================================= 5 DOCKERFILES
h1("5. Dockerfiles")
P("The three Dockerfiles are almost the same. They use `python:3.12-slim`, install the requirements in a "
  "separate layer so Docker can cache it, run as a non-root user, have a `HEALTHCHECK`, and start gunicorn "
  "with 1 worker and 4 threads. I used one worker so the Prometheus counters stay in one process; to "
  "handle more load, Kubernetes adds more pods. The frontend also copies its templates and static files.")
for svc in ("catalog-service", "order-service", "frontend"):
    src(f"services/{svc}/Dockerfile")

# ============================================================================= 6 K8S
h1("6. Kubernetes deployment")
h2("6.1 Deployments and Services")
P("Everything is in the `bookstore` namespace. Each service has its own Deployment and a ClusterIP Service, "
  "so the services find each other by name, for example `http://catalog-service:5001`. The frontend also has "
  "a NodePort on 30080. Every container has CPU and memory requests and limits, readiness and liveness "
  "probes, annotations for Prometheus, and a `preStop` hook (explained in section 9).")
src("k8s/catalog/deployment.yaml")
src("k8s/catalog/service.yaml")
src("k8s/frontend/service.yaml")
h2("6.2 Database and persistent storage")
P("PostgreSQL runs as one pod with the `Recreate` strategy, so two database pods never use the same data "
  "folder. The data folder is on a PersistentVolumeClaim, which binds to a PersistentVolume I created under "
  "Minikube's `/data` folder (this folder is kept when Minikube restarts). The reclaim policy is `Retain`. "
  "The database password is in a Secret.")
src("k8s/database/pv.yaml")
src("k8s/database/pvc.yaml")
src("k8s/database/deployment.yaml", max_lines=51)
h2("6.3 Horizontal Pod Autoscaler")
P("I put the HPA on catalog-service because its recommendations endpoint uses the most CPU. Each pod "
  "requests 100m CPU with a 500m limit. The HPA tries to keep the average CPU at 50% of the request and can "
  "use 2 to 5 pods. It can add 2 pods every 30 seconds. I changed the scale-down wait from the default 300 s "
  "to 60 s so I could see it scale back down during the test.")
src("k8s/catalog/hpa.yaml")
h2("6.4 Rolling updates and recovery")
P("The Deployments use `RollingUpdate` with `maxSurge: 1` and `maxUnavailable: 0`. This means a new pod "
  "has to be ready before an old one is removed. If a pod is deleted, the ReplicaSet makes a new one, and if "
  "a container stops responding, the liveness probe restarts it. Section 8 has the results.")
shot("k8s-resources", "kubectl get deploy,svc,hpa,pv,pvc,pods -n bookstore")

# ============================================================================= 7 MONITORING
h1("7. Monitoring with Prometheus and Grafana")
P("Monitoring is in the `monitoring` namespace. Prometheus has RBAC permissions to find pods and nodes, "
  "and it scrapes every 10 seconds. These are the scrape jobs:")
bullets([
    ("kubernetes-pods: ", "the `/metrics` endpoint of every pod with the `prometheus.io/scrape` annotation (requests, response times, errors)"),
    ("kubernetes-cadvisor: ", "CPU, memory and throttling for each container"),
    ("kubernetes-nodes: ", "kubelet metrics"),
    ("kube-state-metrics: ", "replicas, HPA current and desired replicas, pod ready status and container restarts"),
    ("prometheus: ", "Prometheus itself"),
])
P("Grafana gets its data source and dashboard from ConfigMaps, so nothing has to be set up by hand after "
  "deploying. The dashboard is generated by `monitoring/grafana/build_dashboard.py`. The table shows which "
  "panels cover each requirement:")
table(["Requirement", "Panels"], [
    ["CPU and memory of pods", "Pod CPU usage, pod memory working set, catalog CPU vs request, CPU throttling"],
    ["Number of replicas", "Available replicas, running replicas per deployment, HPA replicas vs CPU target"],
    ["Restarts and pod availability", "Restarts (1h), container restarts, ready pods, ready vs not ready"],
    ["Response time and throughput", "Total req/s, requests per service, p95 response time per service, 5xx error rate, average response time per endpoint"],
], widths=[4.5, 12.1], cap="Grafana dashboard panels", font=8.5)
src("monitoring/prometheus/configmap.yaml", max_lines=80)
shot("grafana-dashboard-full", "Grafana dashboard during the load test")
shot("prometheus-targets", "Prometheus targets page, all jobs up")
shot("prometheus-hpa-query", "Prometheus query for HPA replicas and CPU during scaling")

# ============================================================================= 8 RESULTS
h1("8. Experiments and results")
P("The results in this section were recorded by running the same scripts that the Kubernetes and "
  "Monitoring stages call (`demo-hpa.sh`, `run-evaluation.sh`, `demo-fault-tolerance.sh` and "
  "`demo-rolling-update.sh`) on the Minikube cluster. The raw output files are saved in the "
  "`reports/` folder and are also archived by Jenkins after each run.")
h2("8.1 HPA with slowly increasing load")
P("`scripts/demo-hpa.sh` starts a load generator inside the cluster that keeps calling the recommendations "
  "endpoint. It increases the load in steps of 1, 3 and 6 generator pods, and every 10 seconds it saves the "
  "CPU usage reported by the HPA and the number of replicas.")
if hpa_rows:
    png = TMP / "hpa.png"
    chart_hpa(hpa_rows, png, "catalog-service autoscaling (sampled every 10 s)")
    image(png, "CPU usage and number of replicas while the load increases")
    phases = {}
    for r in hpa_rows:
        ph = phases.setdefault(r["phase"], {"gen": r["load_generators"], "cpu": [], "rep": []})
        ph["cpu"].append(int(r["cpu_utilisation_pct"] or 0))
        ph["rep"].append(int(r["current_replicas"]))
    table(["Phase", "Generator pods", "Max CPU (% of request)", "Replicas (start to end)"],
          [[k, v["gen"], max(v["cpu"]), f"{v['rep'][0]} to {v['rep'][-1]}"] for k, v in phases.items()],
          widths=[3.5, 3, 4, 4], cap="Replicas at each load level")
    P("With 1 and 3 generators the CPU stayed below 50%, so the HPA kept the minimum of 2 pods. With 6 "
      "generators the CPU went up to about 86%. The HPA asked for 4 pods in the next sample, and they were "
      "running 10 seconds after that. After I removed the load, it went back to 2 pods once the 60 second "
      "scale-down window had passed.")
peak = txt(REPORTS / "hpa" / "hpa-peak.txt")
if peak:
    code(peak, title="kubectl get hpa and pods at the highest load")
shot("grafana-hpa", "Grafana HPA panel during the scaling test")

h2("8.2 Performance before and after scaling (Locust)")
P("`load-testing/run-evaluation.sh` runs Locust in a container on the Minikube network and sends requests "
  "to the NodePort. The simulated users browse books, open book pages and recommendations, place orders and "
  "check the status page. The test has four phases of 60 seconds:")
bullets(["Normal load, HPA at minimum",
         "High load with the HPA turned off and catalog-service fixed at 1 pod",
         "High load with the HPA on while it is scaling up",
         "High load after scaling has finished"], style="List Number")
if load_summary:
    cols = ["Phase", "Requests", "Failures", "Req/s", "Avg ms", "p95 ms", "p99 ms", "catalog replicas", "peak CPU % of request"]
    table(cols, [[r.get(c, "") for c in cols] for r in load_summary],
          widths=[3.2, 1.6, 1.4, 1.2, 1.3, 1.3, 1.3, 2.1, 2.2], cap="Locust results", font=8)
    png = TMP / "load.png"
    chart_load(load_summary, png)
    image(png, "Average, p95 and p99 response time in each phase")
    try:
        nh = next(r for r in load_summary if "no-hpa" in r["Phase"])
        sc = next(r for r in load_summary if "scaled" in r["Phase"])
        d95 = round(100 * (float(nh["p95 ms"]) - float(sc["p95 ms"])) / float(nh["p95 ms"]))
        d99 = round(100 * (float(nh["p99 ms"]) - float(sc["p99 ms"])) / float(nh["p99 ms"]))
        P(f"At high load (about {nh['Req/s']} req/s against {load_summary[0]['Req/s']} at normal load), one "
          f"catalog-service pod went above its CPU request ({nh['peak CPU % of request']}%). The average "
          f"response time did not change much, but the slowest requests got slower (p99 went from "
          f"{load_summary[0]['p99 ms']} to {nh['p99 ms']} ms) and one request failed. After the HPA scaled to "
          f"{sc['catalog replicas'].split('-')[-1]} pods, p95 dropped by {d95}% ({nh['p95 ms']} to "
          f"{sc['p95 ms']} ms), p99 dropped by {d99}% ({nh['p99 ms']} to {sc['p99 ms']} ms), and no requests "
          "failed. The number of requests per second is the same in phases 2 to 4 because Locust used the same "
          "number of users. So the benefit of scaling shows up as lower and more stable response times, not as "
          "more requests per second. CPU per pod still reached the 500m limit (200% of the request) during "
          "scaling, which is why the HPA kept adding pods.")
    except (StopIteration, KeyError, ValueError, ZeroDivisionError):
        pass
shot("locust-report", "Locust report in Jenkins")

h2("8.3 Fault tolerance")
rec = txt(REPORTS / "fault-tolerance" / "recovery.txt")
P("`scripts/demo-fault-tolerance.sh` sends a request to the home page every 0.25 seconds during the whole "
  "test. While it runs, the script force-deletes a frontend pod and deletes a catalog-service pod. It also "
  "kills the gunicorn process inside an order-service container to simulate a crash. Kubernetes creates new "
  "pods for the deleted ones, and the kubelet restarts the crashed container.")
if rec:
    code(rec, title="reports/fault-tolerance/recovery.txt")
before = txt(REPORTS / "fault-tolerance" / "pods-before.txt")
after = txt(REPORTS / "fault-tolerance" / "pods-after.txt")
if before and after:
    code(before, title="Pods before")
    code(after, title="Pods after (new pod names, order-service restart count went up)")
P("All requests succeeded because each service had a second pod that kept working while the new pod "
  "started. The new pods were ready in about 6 seconds.")

h2("8.4 Rolling update")
ru = txt(REPORTS / "rolling-update" / "summary.txt")
P("The pipeline first deploys the previous release and then updates all Deployments to the new build "
  "(`scripts/demo-rolling-update.sh`), while a script keeps sending requests. The rollout history and the "
  "version returned by the app show that the update worked.")
if ru:
    code(ru, title="reports/rolling-update/summary.txt")
hist = txt(REPORTS / "rolling-update" / "history.txt")
if hist:
    code(hist, title="kubectl rollout history")

# ============================================================================= 9 PROBLEMS
h1("9. Problems faced and how I fixed them")
P("These are the problems I found while testing. For each one I measured it, made a change, and measured "
  "again. The results from before the fixes are in `docs/evidence/`.")
fp_before = txt(EVIDENCE / "fault-recovery-BEFORE-minreplicas2.txt")
ru_before = txt(EVIDENCE / "rolling-update-summary-BEFORE-prestop.txt")


def avail(s):
    m = re.search(r"\(([\d.]+%)\)", s)
    return m.group(1) if m else "-"


table(["Problem", "Cause", "Fix", "Result"], [
    ["Some requests failed during rolling updates (connection refused)",
     "A pod that was shutting down stopped accepting connections before it was removed from the Service",
     "Added `preStop: sleep 5` to the containers, `maxUnavailable: 0`, readiness probe on `/ready`",
     f"Successful requests during rollout: {avail(ru_before)} before, {avail(ru)} after"],
    ["Requests failed when a catalog-service pod was deleted",
     "HPA `minReplicas` was 1, so there was only one catalog pod when there was no load",
     "Set `minReplicas: 2`, and 2 replicas for frontend and order-service",
     f"Successful requests during the test: {avail(fp_before)} before, {avail(rec)} after"],
    ["First HPA test did not scale for 3 minutes, then jumped to 5 pods with CPU at 406%",
     "The load generator image was still downloading, so the low load steps never ran, and then all generators started together",
     "The script now waits for the load generator to be running before each step, pulls images first, and uses smaller steps (1, 3, 6)",
     "Scaling is gradual: 2 pods until CPU goes over the target, then 4"],
    ["Random failures and a limit on response times in Locust",
     "Locust went through `kubectl port-forward`, which is slow, and gunicorn's 2 s keep-alive closed connections Locust was about to reuse",
     "Run Locust in a container on the Minikube network against the NodePort, set gunicorn `--keep-alive 5`",
     "0 or 1 failures per ~1,800 requests, p99 45 ms at normal load"],
    ["Jenkins did not start with my `casc.yaml`",
     "I used the `crumbIssuer` option, which newer Jenkins versions removed",
     "Removed it and tested the file on a local Jenkins first",
     "Jenkins, credentials and the job are created automatically"],
    ["EC2 calls refused in my AWS account",
     "The organization's SCP denies EC2 and Lightsail actions in the Proof of Concept account",
     "Ran the same Jenkins config locally with a Cloudflare tunnel for the webhook while the account issue is fixed",
     "Pipeline and webhook work the same way; no AWS cost"],
], widths=[3.6, 4.3, 4.6, 4.1], cap="Problems and fixes", font=8)
P("The main bottleneck at high load is the recommendations endpoint in catalog-service, which uses a lot of "
  "CPU. A single pod hits its 500m CPU limit and gets throttled, which can be seen in the CPU throttling "
  "panel and in the p99 response time. Adding pods with the HPA spreads the load and brings the slow "
  "requests down (section 8.2). Other choices that helped: one gunicorn worker with threads per pod (correct "
  "metrics and less memory), a readiness probe that checks the database so pods only get traffic when they "
  "can serve it, and a shorter scale-down window so unused pods are removed sooner.")

# ============================================================================= 10 CLEANUP
h1("10. Cleanup")
P("The Cleanup stage first prints the URLs of the app, Prometheus and Grafana and waits "
  "`CLEANUP_DELAY_MINUTES` (10 minutes by default) so I can check everything. Then `scripts/cleanup.sh` "
  "deletes the `bookstore` namespace (Deployments, Services, HPA, ConfigMap, Secret and PVC), the "
  "PersistentVolume and its data, the `monitoring` namespace with the Prometheus and kube-state-metrics "
  "cluster roles, the functional test containers and network, and the local Docker images of the project. "
  "The same script also runs if the pipeline fails and `CLEANUP_ON_FAILURE` is on.")
src("scripts/cleanup.sh")
shot("jenkins-console-cleanup", "Console output of the Cleanup stage")

# ============================================================================= 11 REFS
h1("11. Links")
table(["", ""], [
    ["GitHub repository", GITHUB],
    ["Jenkins job", "bookstore-pipeline (defined in infra/aws/jenkins/casc.yaml)"],
    ["catalog-service image", f"docker.io/{DOCKERHUB_USER}/bookstore-catalog (tags build-N, commit id, latest)"],
    ["order-service image", f"docker.io/{DOCKERHUB_USER}/bookstore-orders (tags build-N, commit id, latest)"],
    ["frontend image", f"docker.io/{DOCKERHUB_USER}/bookstore-frontend (tags build-N, commit id, latest)"],
], widths=[4.5, 12.1], font=9.5)

# ============================================================================= APPENDIX
page_break()
h1("12. Appendix")
h2("A. Jenkinsfile")
src("Jenkinsfile")
h2("B. Other Kubernetes files")
for f in ("k8s/00-namespace.yaml", "k8s/01-config.yaml", "k8s/database/service.yaml",
          "k8s/orders/deployment.yaml", "k8s/orders/service.yaml", "k8s/frontend/deployment.yaml"):
    src(f)
h2("C. Monitoring files")
for f in ("monitoring/prometheus/rbac.yaml", "monitoring/prometheus/deployment.yaml"):
    src(f)
src("monitoring/grafana/grafana.yaml", max_lines=120)
h2("D. Jenkins configuration (JCasC)")
src("infra/aws/jenkins/casc.yaml")
# footer page numbers
for s in doc.sections:
    fp = s.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for kind, txt_ in (("begin", None), (None, "PAGE"), ("end", None)):
        r = fp.add_run()
        if kind:
            fc = OxmlElement("w:fldChar")
            fc.set(qn("w:fldCharType"), kind)
            r._r.append(fc)
        else:
            it = OxmlElement("w:instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = txt_
            r._r.append(it)
        r.font.size = Pt(9)

doc.save(OUT)
print("wrote", OUT)
if missing_shots:
    print("screenshots not found (sections left without them):", ", ".join(missing_shots))
