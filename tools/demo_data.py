import json
import sys
import urllib.request
from datetime import date, timedelta

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8780"
T = date.today()


def d(n):
    return (T + timedelta(days=n)).isoformat()


def post(table, data):
    req = urllib.request.Request(f"{BASE}/api/{table}", data=json.dumps(data).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode()).get("id")


p1 = post("projects", {"title": "Thesis, Chapter 2", "description": "Write the second chapter and prepare the figures.", "status": "Active", "domain": "Thesis", "deadline": d(75)})
p2 = post("projects", {"title": "Article on city trees", "description": "Survey of 40 streets, analysis and writing.", "status": "Active", "domain": "Ecology", "deadline": d(40)})
p3 = post("projects", {"title": "Teaching: Statistics 101", "description": "Exercise sessions and grading.", "status": "Active", "domain": "Teaching", "deadline": d(50)})
p4 = post("projects", {"title": "Conference talk", "description": "20-minute talk and slides.", "status": "Planning", "domain": "Communication", "deadline": d(28)})

tasks = [
    (p1, "Write the methods section", "In Progress", "High", d(5), 120),
    (p1, "Redraw figure 3", "To Do", "High", d(9), 90),
    (p1, "Check the reference list", "To Do", "Normal", d(14), 60),
    (p2, "Draft the introduction", "In Review", "High", d(3), 90),
    (p2, "Clean the survey data", "To Do", "Normal", d(7), 60),
    (p2, "Fix the units in table 2", "Done", "Normal", d(-2), 45),
    (p3, "Prepare exercise sheet 6", "To Do", "Normal", d(2), 60),
    (p3, "Grade the quizzes", "In Progress", "Low", d(4), 90),
    (p4, "Outline of the talk", "To Do", "Normal", d(10), 45),
    (p4, "Make the slides", "To Do", "High", d(20), 180),
    (None, "Renew library books", "To Do", "Low", d(6), 15),
]
for pid, title, status, prio, dl, est in tasks:
    post("tasks", {"project_id": pid, "title": title, "status": status, "priority": prio, "deadline": dl,
                   "estimate_min": est, "task_type": "Research", "planned_date": T.isoformat() if status == "In Progress" else ""})

post("meetings", {"title": "Team meeting", "meeting_date": d(2), "meeting_time": "10:00", "start_time": "10:00", "end_time": "11:00", "meeting_type": "Team Meeting", "location": "Room 12", "project_id": p2, "recur_freq": "weekly", "recur_until": d(120)})
post("meetings", {"title": "Department seminar", "meeting_date": d(4), "meeting_time": "14:00", "start_time": "14:00", "end_time": "15:00", "meeting_type": "Seminar", "location": "Room B-201"})
post("meetings", {"title": "Reading group", "meeting_date": d(1), "meeting_time": "11:30", "start_time": "11:30", "end_time": "12:30", "meeting_type": "Team Meeting", "location": "Library"})

for t, c, h1, h2, done in [("Morning reading", "Research", "09:00", "09:45", 1), ("Deep work: methods section", "Research", "10:00", "12:00", 0),
                           ("Lunch break", "Personal", "12:00", "13:00", 0), ("Exercise sheet 6", "Research", "13:30", "14:30", 0),
                           ("Walk", "Health", "17:30", "18:15", 0)]:
    post("daily_tasks", {"title": t, "category": c, "done": done, "task_date": T.isoformat(), "task_time": h1, "task_time_end": h2})

for t, md, pid in [("Chapter 2 draft", d(30), p1), ("Submit the article", d(40), p2), ("Talk", d(28), p4)]:
    post("milestones", {"title": t, "milestone_date": md, "project_id": pid, "done": 0})

post("notes", {"title": "Survey plan", "content": "Forty streets, two visits each: one in \\textbf{spring}, one in \\textbf{autumn}.\n\nMean height per street: $\\bar{h} = \\frac{1}{n}\\sum_{i=1}^{n} h_i$.\n\nSee [[Field equipment]].", "tags": "survey,trees", "project_id": p2, "category": "Research"})
post("notes", {"title": "Field equipment", "content": "\\begin{itemize}\n\\item Measuring tape\n\\item Camera\n\\item Notebook\n\\end{itemize}\nLinked to [[Survey plan]].", "tags": "survey", "project_id": p2, "category": "Research"})
post("notes", {"title": "Ideas for the talk", "content": "Start with one picture. One result, one example, one open question.", "tags": "talk", "project_id": p4, "category": "New ideas"})
post("inbox", {"title": "Ask about the travel grant", "source": "Capture"})
post("inbox", {"title": "Read the new report friday 1h #reading", "source": "Capture"})
post("achievements", {"title": "First article accepted", "win_type": "Publication", "win_date": d(-12)})
print("demo data added to", BASE)
