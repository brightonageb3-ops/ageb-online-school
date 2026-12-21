"""AGEB course directory and approved tuition. Course outlines are introductory."""
MONTHLY_TUITION=150000
SCHOOL_CHOICES=[("primary","Primary education"),("olevel","O'Level education"),("alevel","A'Level education")]
DEPARTMENTS=[
 {"name":"Languages","id":"languages","description":"Learn practical speaking, listening, reading and writing. Beginner, intermediate and advanced groups can be arranged with the school.","courses":[
  {"id":"kiswahili","name":"Kiswahili","outline":"Greetings, vocabulary, pronunciation, grammar and everyday conversations.","preview":"Habari? — How are you?\nNzuri, asante. — Fine, thank you.\nJina langu ni ... — My name is ...\nPractice: greet someone and introduce yourself in Kiswahili."},
  {"id":"arabic","name":"Arabic","outline":"Arabic script, letter sounds, vocabulary, greetings and conversation in Modern Standard Arabic.","preview":"السلام عليكم — Peace be upon you.\nوعليكم السلام — And peace be upon you.\nشكراً — Thank you.\nPractice: recognise and copy these expressions from right to left."},
  {"id":"french","name":"French","outline":"Pronunciation, vocabulary, everyday dialogue, grammar, reading and writing.","preview":"Bonjour — Hello.\nComment allez-vous ? — How are you? (formal)\nMerci — Thank you.\nJe m’appelle ... — My name is ...\nPractice: introduce yourself in French."}]},
 {"name":"Adult education","id":"adult","description":"Flexible, supportive learning for adult and older learners, whether returning to education or developing everyday skills.","courses":[
  {"id":"adult-literacy","name":"Adult English literacy","outline":"Reading, writing, everyday communication and confidence."},
  {"id":"adult-numeracy","name":"Everyday Mathematics","outline":"Number skills, measurements, budgeting and everyday problem-solving."},
  {"id":"adult-digital","name":"Adult digital literacy","outline":"Using a smartphone or computer, email, digital safety and internet basics."},
  {"id":"adult-business","name":"Business and entrepreneurship skills","outline":"Business planning, customer communication and basic record keeping."}]},
 {"name":"Computer and digital skills","id":"computer","description":"Practical short courses for new and experienced computer users. Contact the school to confirm course duration and schedule.","courses":[
  {"id":"computer-basics","name":"Basic Computer Skills","outline":"Files, folders, keyboard, mouse and everyday computer tasks."},
  {"id":"word","name":"Microsoft Word","outline":"Create, format and print professional documents."},
  {"id":"excel","name":"Microsoft Excel","outline":"Worksheets, formulas, tables, charts and practical records."},
  {"id":"powerpoint","name":"Microsoft PowerPoint","outline":"Design clear presentations and practise presenting."},
  {"id":"internet-email","name":"Internet and Email","outline":"Browse safely, use email and manage digital communication."},
  {"id":"graphics-canva","name":"Graphic Design and Canva","outline":"Design posters, social media graphics and visual materials."},
  {"id":"website-design","name":"Website Design","outline":"Build accessible web pages with HTML, CSS and publishing basics."},
  {"id":"python","name":"Python Programming","outline":"Variables, conditions, loops, functions and small programs."},
  {"id":"ai-tools","name":"Artificial Intelligence Tools","outline":"Use AI tools effectively, check outputs and protect private information."},
  {"id":"digital-marketing","name":"Digital Marketing","outline":"Social media strategy, content, audiences and campaign planning."},
  {"id":"accounting","name":"Computerised Accounting","outline":"Digital records, verified transactions and basic bookkeeping workflows."},
  {"id":"video-editing","name":"Video Editing and Content Creation","outline":"Plan, edit and export videos for online audiences."}]}
]
CHOICES=SCHOOL_CHOICES+[(c["id"],c["name"]) for d in DEPARTMENTS for c in d["courses"]]
COURSES=dict(CHOICES)
