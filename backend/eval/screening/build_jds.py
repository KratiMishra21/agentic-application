from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
OUTPUT_PATH = REPO_ROOT / "data" / "jds.json"

JOBS = [
    {
        "id": "JD01",
        "title": "Software Engineer (Backend)",
        "description": "We are looking for a Backend Software Engineer to build reliable, scalable backend systems. Design RESTful APIs, implement business logic, optimize database performance. Strong foundation in data structures, algorithms, distributed systems required.",
        "keywords": "Python, FastAPI, PostgreSQL, REST API, distributed systems, Docker",
        "budget": 1800000,
    },
    {
        "id": "JD02",
        "title": "Data Analyst",
        "description": "Seeking a Data Analyst to transform datasets into insights. Collect, clean, validate, analyze data, create dashboards and reports, provide data-driven recommendations.",
        "keywords": "SQL, Python, Tableau, PowerBI, statistics, data visualization, Excel",
        "budget": 1200000,
    },
    {
        "id": "JD03",
        "title": "Machine Learning Engineer",
        "description": "Hiring a Machine Learning Engineer to develop end-to-end ML pipelines, preprocess datasets, train and deploy ML and deep learning models. MLOps, cloud platforms, production AI systems experience required.",
        "keywords": "Python, TensorFlow, PyTorch, scikit-learn, MLOps, deep learning, NLP, cloud",
        "budget": 2200000,
    },
    {
        "id": "JD04",
        "title": "Frontend Developer",
        "description": "Looking for a Frontend Developer to create responsive web applications. Implement interfaces using modern JS frameworks, integrate APIs, optimize performance.",
        "keywords": "React, JavaScript, TypeScript, HTML, CSS, Next.js, REST API, responsive design",
        "budget": 1600000,
    },
    {
        "id": "JD05",
        "title": "Full Stack Developer",
        "description": "Seeking a Full Stack Developer to build end-to-end web applications. Design UIs, develop backend services, manage databases, deploy to cloud platforms.",
        "keywords": "React, Node.js, Python, PostgreSQL, AWS, Docker, REST API, Git",
        "budget": 1750000,
    },
    {
        "id": "JD06",
        "title": "DevOps Engineer",
        "description": "Looking for a DevOps Engineer to streamline deployment pipelines, manage cloud infrastructure, automate deployments, monitor system performance.",
        "keywords": "Kubernetes, Docker, Terraform, AWS, CI/CD, Jenkins, Linux, monitoring",
        "budget": 1900000,
    },
    {
        "id": "JD07",
        "title": "UI/UX Designer",
        "description": "Seeking a UI/UX Designer to design digital experiences. Conduct user research, create wireframes, prototypes, and high-fidelity designs.",
        "keywords": "Figma, Adobe XD, wireframing, prototyping, user research, design systems",
        "budget": 1400000,
    },
    {
        "id": "JD08",
        "title": "Cybersecurity Analyst",
        "description": "Hiring a Cybersecurity Analyst to protect digital infrastructure. Monitor security events, investigate incidents, perform vulnerability assessments.",
        "keywords": "SIEM, penetration testing, vulnerability assessment, compliance, firewall, incident response",
        "budget": 1700000,
    },
    {
        "id": "JD09",
        "title": "Business Analyst",
        "description": "Looking for a Business Analyst to bridge business and technical solutions. Gather requirements, identify process improvements, translate business goals into specs.",
        "keywords": "requirements gathering, stakeholder management, JIRA, Agile, process analysis, SQL",
        "budget": 1500000,
    },
    {
        "id": "JD10",
        "title": "Cloud Engineer",
        "description": "Seeking a Cloud Engineer to design and maintain cloud infrastructure. Automate provisioning, optimize resources, implement monitoring, support deployments.",
        "keywords": "AWS, Azure, GCP, Terraform, Kubernetes, cloud security, Infrastructure as Code",
        "budget": 2000000,
    },
]


def main() -> None:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(JOBS, indent=2), encoding="utf-8")
    print(f"Wrote {len(JOBS)} jobs to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
