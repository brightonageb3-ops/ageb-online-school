"""Original, introductory study content. These are practice activities, not exams."""
def q(prompt, options, correct, hint, reason):
    return dict(prompt=prompt, options=options, correct=correct, hint=hint, reason=reason)

def topic(level, subject, title, explanation, example, questions):
    return dict(level=level, subject=subject, title=title, explanation=explanation,
                example=example, questions=questions)

TOPICS = {
    "fractions": topic("Primary", "Mathematics", "Simple fractions",
        "A fraction represents equal parts of a whole. The denominator tells you how many equal parts make the whole. The numerator tells you how many parts are counted. Equivalent fractions describe the same amount.",
        "If a whole is divided into 8 equal pieces and you take 4, the fraction is 4/8 = 1/2. Half of 12 is 12 ÷ 2 = 6.", [
        q("What is one quarter of 20?", ["4", "5", "10"], 1, "Divide 20 into four equal groups.", "20 ÷ 4 = 5."),
        q("Which is equal to 1/2?", ["2/3", "2/5", "3/6"], 2, "Multiply the top and bottom of 1/2 by the same number.", "3/6 simplifies to 1/2."),
        q("In 3/7, what is the denominator?", ["7", "3", "10"], 0, "Look at the bottom number.", "The denominator is 7.")]),
    "place-value": topic("Primary", "Mathematics", "Place value",
        "A digit's value depends on its position. From right to left, the positions are ones, tens, hundreds, thousands and so on.",
        "In 3,482, the 4 represents 400, the 8 represents 80, and the 2 represents 2.", [
        q("What is the value of 6 in 6,205?", ["600", "60", "6,000"], 2, "It is in the thousands position.", "6 × 1,000 = 6,000."),
        q("Which has 7 in the tens place?", ["172", "712", "127"], 0, "The tens digit is second from the right.", "172 contains 7 tens."),
        q("Write 500 + 40 + 3 as a number.", ["534", "543", "453"], 1, "Put the hundreds, tens and ones in order.", "5 hundreds, 4 tens and 3 ones make 543.")]),
    "skeletal-system": topic("Primary", "Science", "The skeletal system",
        "The skeleton supports the body, protects important organs and helps us move. Bones meet at joints. Muscles pull on bones to produce movement.",
        "The skull protects the brain; the rib cage helps protect the heart and lungs. The knee bends at a joint.", [
        q("Which part protects the brain?", ["Skull", "Rib cage", "Knee"], 0, "Think of the hard bones around the head.", "The skull protects the brain."),
        q("Where do two bones meet?", ["A lung", "A joint", "A tooth"], 1, "Think about the elbow or knee.", "A joint is where bones meet."),
        q("What helps bones move?", ["Hair", "Skin alone", "Muscles"], 2, "They contract and pull.", "Muscles pull on bones.")]),
    "sentences": topic("Primary", "English", "Complete sentences",
        "A sentence expresses a complete thought. A simple sentence usually has a subject and a verb. Begin with a capital letter and finish with suitable punctuation.",
        "In “The learner reads a book.” the subject is “The learner” and the verb is “reads”.", [
        q("Which is a complete sentence?", ["The blue book", "She reads.", "Running quickly"], 1, "Look for a subject and verb expressing a complete thought.", "She is the subject and reads is the verb."),
        q("What is the verb in “Birds fly”?", ["Birds", "The sentence", "fly"], 2, "Find the action word.", "Fly describes what birds do."),
        q("Which mark ends a direct question?", ["?", ".", ","], 0, "Think of “Where are you going”", "A question mark ends a direct question.")]),
    "maps": topic("Primary", "Social studies", "Map directions",
        "A map represents places using symbols and a scale. The four main compass directions are north, east, south and west. A map key explains the symbols.",
        "If the school is north of the market, the market is south of the school.", [
        q("Which direction is opposite east?", ["North", "West", "South"], 1, "East and west form an opposite pair.", "West is opposite east."),
        q("What explains map symbols?", ["A map key", "A timetable", "A title alone"], 0, "Think of a legend.", "The key explains what symbols mean."),
        q("Which direction is opposite south?", ["West", "East", "North"], 2, "Think of the compass.", "North is opposite south.")]),
    "linear-equations": topic("O'Level", "Mathematics", "Linear equations",
        "An equation states that two expressions are equal. To isolate an unknown, perform the same operation on both sides. Check the solution by substituting it back into the original equation.",
        "Solve 3x + 5 = 20. Subtract 5 from both sides: 3x = 15. Divide by 3: x = 5. Check: 3(5) + 5 = 20.", [
        q("Solve 2x + 4 = 14.", ["x = 9", "x = 5", "x = 7"], 1, "Subtract 4, then divide by 2.", "2x = 10, so x = 5."),
        q("Solve x − 7 = 3.", ["x = 4", "x = −4", "x = 10"], 2, "Add 7 to each side.", "x = 3 + 7 = 10."),
        q("Solve 4x = 28.", ["x = 7", "x = 24", "x = 32"], 0, "Divide both sides by 4.", "28 ÷ 4 = 7.")]),
    "cells": topic("O'Level", "Biology", "Plant and animal cells",
        "Cells are basic units of life. The cell membrane controls movement of substances into and out of a cell. The nucleus contains genetic material. Typical plant cells also have a cell wall and many green plant cells contain chloroplasts.",
        "Chloroplasts contain chlorophyll, which absorbs light energy for photosynthesis. Both typical plant and animal cells have a cell membrane.", [
        q("What controls movement of substances across a cell boundary?", ["Cell membrane", "Nucleus", "Chlorophyll"], 0, "Think of the boundary present in animal and plant cells.", "The cell membrane regulates movement."),
        q("What contains most genetic material in a typical animal cell?", ["Cell wall", "Nucleus", "Vacuole"], 1, "It is the main location of chromosomes.", "The nucleus contains most genetic material."),
        q("Which structure is involved in photosynthesis?", ["Cell membrane", "Ribosome", "Chloroplast"], 2, "It contains chlorophyll.", "Chloroplasts are the site of photosynthesis in green plant cells.")]),
    "speed": topic("O'Level", "Physics", "Speed and motion",
        "Average speed is total distance divided by total time. Use consistent units. Speed is a scalar; velocity includes direction. Acceleration is change in velocity per unit time.",
        "A cyclist travels 120 metres in 20 seconds. Average speed = 120 ÷ 20 = 6 m/s.", [
        q("A person walks 80 m in 20 s. What is the average speed?", ["2 m/s", "4 m/s", "1,600 m/s"], 1, "Distance divided by time.", "80 ÷ 20 = 4 m/s."),
        q("Which quantity includes direction?", ["Speed", "Distance", "Velocity"], 2, "Velocity is a vector.", "Velocity describes speed in a direction."),
        q("A car travels at 10 m/s for 5 s at constant speed. Distance?", ["50 m", "2 m", "15 m"], 0, "Multiply speed by time.", "10 × 5 = 50 m.")]),
    "atoms": topic("O'Level", "Chemistry", "Atoms and elements",
        "An element is made of atoms with the same number of protons. An atom contains a nucleus with protons and usually neutrons, with electrons outside the nucleus. A neutral atom has equal numbers of protons and electrons.",
        "Carbon has atomic number 6, so all carbon atoms have 6 protons. A neutral carbon atom has 6 electrons.", [
        q("What determines an element's atomic number?", ["Neutrons", "Protons", "Electron shells"], 1, "The positive particles in the nucleus.", "Atomic number equals proton number."),
        q("A neutral atom has 8 protons. How many electrons?", ["16", "4", "8"], 2, "The positive and negative charges balance.", "It has 8 electrons."),
        q("Which particle has negative electric charge?", ["Electron", "Proton", "Neutron"], 0, "It is outside the nucleus.", "An electron carries negative charge.")]),
    "differentiation": topic("A'Level", "Mathematics", "Differentiation of powers",
        "Differentiation finds the rate of change of a function. For a power xⁿ, the derivative is n times x raised to n−1. A constant has derivative zero. Apply the rule to each term.",
        "If y = 3x² + 2x − 7, then dy/dx = 6x + 2. At x = 2, the gradient is 14.", [
        q("Differentiate x³.", ["3x²", "x²", "3x"], 0, "Multiply by 3 and reduce the exponent by 1.", "The derivative is 3x²."),
        q("Differentiate 5x² + 4.", ["5x", "10x", "10x + 4"], 1, "The constant's derivative is zero.", "The derivative is 10x."),
        q("For y = x², what is the gradient at x = 3?", ["3", "9", "6"], 2, "Differentiate first, then substitute 3.", "dy/dx = 2x, so the gradient is 6.")]),
    "forces": topic("A'Level", "Physics", "Newton's second law",
        "For a body of constant mass in an inertial frame, the net force equals mass multiplied by acceleration. Use newtons, kilograms and metres per second squared. The net force is the vector sum of all forces.",
        "A 4 kg body has a net force of 12 N to the right. Its acceleration is 12 ÷ 4 = 3 m/s² to the right.", [
        q("A 5 kg body accelerates at 2 m/s². Net force?", ["2.5 N", "10 N", "7 N"], 1, "Multiply mass by acceleration.", "F = ma = 5 × 2 = 10 N."),
        q("A 20 N net force acts on 4 kg. Acceleration?", ["80 m/s²", "16 m/s²", "5 m/s²"], 2, "Rearrange F = ma.", "a = 20 ÷ 4 = 5 m/s²."),
        q("If net force is zero, what is acceleration?", ["Zero", "Always positive", "Always negative"], 0, "F = ma, and mass is nonzero.", "Acceleration is zero; velocity is constant.")]),
    "enzymes": topic("A'Level", "Biology", "Enzymes",
        "Enzymes are biological catalysts. They increase reaction rates without being consumed in the overall reaction. Substrates bind at the active site. Temperature and pH affect how well many enzymes function; extreme conditions may alter their structure.",
        "Amylase catalyses the breakdown of starch into shorter sugars. Enzyme activity can be investigated by measuring reaction rate at different temperatures while keeping other variables constant.", [
        q("What does an enzyme do?", ["Is always consumed", "Catalyses a reaction", "Changes the reaction into an element"], 1, "Think about reaction rate.", "An enzyme speeds up a reaction without being consumed overall."),
        q("Where does the substrate bind?", ["Active site", "Cell wall", "Atomic nucleus"], 0, "The binding region has a particular shape.", "The substrate binds at the active site."),
        q("Why keep pH constant when investigating temperature?", ["To stop every reaction", "To make temperature constant", "To isolate the effect of temperature"], 2, "Change only the independent variable.", "Keeping pH constant helps isolate temperature's effect.")]),
    "kiswahili-greetings": topic("Language", "Kiswahili", "Greetings and courtesy",
        "Habari? is a common greeting asking how things are. Nzuri means good/fine. Asante means thank you. Tafadhali means please. Practice short exchanges politely.",
        "A: Habari? B: Nzuri, asante. A: Karibu. (Welcome.)", [
        q("What means thank you?", ["Tafadhali", "Asante", "Habari"], 1, "Use it to express gratitude.", "Asante means thank you."),
        q("Which word means please?", ["Tafadhali", "Nzuri", "Asante"], 0, "Use it when making a polite request.", "Tafadhali means please."),
        q("How can you answer Habari? if you are well?", ["Asante alone", "Karibu", "Nzuri"], 2, "Say that things are good.", "Nzuri is a common response.")]),
    "arabic-greetings": topic("Language", "Arabic", "Everyday greetings",
        "Arabic is written from right to left. مرحبًا (marhaban) means hello. شكرًا (shukran) means thank you. نعم (naʿam) means yes. Learn the Arabic words and practise with a teacher.",
        "مرحبًا — شكرًا. Start with a greeting and use the second word to express gratitude.", [
        q("Which Arabic word means thank you?", ["نعم", "شكرًا", "مرحبًا"], 1, "It is transliterated shukran.", "شكرًا means thank you."),
        q("Which word means yes?", ["نعم", "مرحبًا", "شكرًا"], 0, "It is transliterated naʿam.", "نعم means yes."),
        q("In which direction is ordinary Arabic text written?", ["Left to right", "Top to bottom", "Right to left"], 2, "Look at how Arabic words are arranged.", "Arabic text is written right to left.")]),
    "french-greetings": topic("Language", "French", "Greetings and introductions",
        "Bonjour means hello or good day. Merci means thank you. Je m'appelle introduces your name. Au revoir means goodbye. Practise polite everyday expressions.",
        "Bonjour ! Je m'appelle Amina. Merci et au revoir ! (Hello! My name is Amina. Thank you and goodbye!)", [
        q("Which means thank you?", ["Bonjour", "Merci", "Au revoir"], 1, "Use it to express thanks.", "Merci means thank you."),
        q("Which means goodbye?", ["Au revoir", "Bonjour", "Merci"], 0, "Use it when leaving.", "Au revoir means goodbye."),
        q("Which phrase introduces a name?", ["Merci", "Au revoir", "Je m'appelle…"], 2, "It means my name is.", "Je m'appelle introduces your name.")]),
    "spreadsheets": topic("Computer skills", "Spreadsheets", "Cells and simple formulas",
        "A spreadsheet contains rows and columns. A cell address combines its column letter and row number. Formulas usually start with = and can perform calculations. SUM adds a range of numbers.",
        "If A1 contains 5 and A2 contains 7, =SUM(A1:A2) returns 12.", [
        q("Which is a cell address?", ["A2", "SUM", "Row only"], 0, "Combine a column letter and row number.", "A2 means column A, row 2."),
        q("What symbol begins a formula?", ["#", "=", "?"], 1, "Think of =SUM(A1:A2).", "A formula starts with an equals sign."),
        q("What does =SUM(A1:A3) calculate?", ["Only A1", "The largest number", "The total of A1 through A3"], 2, "SUM means add.", "It adds the numeric values in the range.")]),
    "file-management": topic("Computer skills", "Digital literacy", "Files and folders",
        "A file stores information; a folder organises files and other folders. Meaningful filenames make documents easier to find. Keep backups of important work in a trusted location.",
        "Save your assignment as English-Revision.docx in a School folder. Copy it to a trusted backup location so another copy exists.", [
        q("What is a folder used for?", ["Creating a password", "Organising files", "Changing the screen colour"], 1, "Think of a physical filing cabinet.", "Folders organise files."),
        q("Which filename is clearer for a maths exercise?", ["Maths-Fractions.docx", "Untitled123", "file"], 0, "Choose a name that describes the contents.", "Maths-Fractions.docx identifies the work."),
        q("Why make a backup?", ["To erase the original", "To prevent naming files", "To have another copy if the original is lost"], 2, "Think of recovering lost work.", "A backup helps recover work.")]),
    "percentages": topic("Adult education", "Functional numeracy", "Everyday percentages",
        "A percentage is a fraction out of 100. To find a percentage of an amount, multiply the amount by the percentage divided by 100. To find what percentage a part represents, divide the part by the whole and multiply by 100.",
        "20% of 50,000 is 0.20 × 50,000 = 10,000. If 25 of 100 items are used, that is 25%.", [
        q("What is 10% of 60,000?", ["600", "6,000", "60"], 1, "Divide by 10.", "60,000 ÷ 10 = 6,000."),
        q("What fraction equals 25%?", ["1/4", "1/2", "3/4"], 0, "25 out of 100 simplifies.", "25/100 = 1/4."),
        q("30 out of 60 is what percentage?", ["30%", "60%", "50%"], 2, "30 is half of 60.", "30 ÷ 60 × 100 = 50%.")]),
}
LEVELS = ("Primary", "O'Level", "A'Level", "Language", "Computer skills", "Adult education")
