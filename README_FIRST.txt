AGEB ONLINE SCHOOL WEBSITE — START HERE

1. Extract this ZIP into a normal folder on your Windows computer.
2. Install Python 3 from https://www.python.org/downloads/ if needed. During installation tick "Add Python to PATH".
3. Open the extracted folder and double-click start_windows.bat.
4. Wait for packages to install. Keep the black command window open.
5. Open Chrome or Edge and visit http://127.0.0.1:5000.
6. To stop it, click the black window and press CTRL+C.

PUBLISH IT PUBLICLY
You need your own GitHub and Render accounts. Sign in yourself and never share passwords.
1. Create a GitHub repository named ageb-online-school.
2. Upload the CONTENTS of this extracted folder to the repository (not the ZIP file). app.py, requirements.txt, render.yaml, templates and static must be at the top level.
3. Sign in to Render at https://render.com/
4. Choose New > Blueprint, connect GitHub and select ageb-online-school. If Blueprint is unavailable, choose New > Web Service and configure:
   Runtime: Python 3
   Build command: pip install -r requirements.txt
   Start command: gunicorn app:app
5. Deploy. Wait for Render to show Live, then open the public .onrender.com URL.
6. Test the public link on a phone using mobile data.

HOSTING NOTE
Render's free web service can sleep after 15 minutes without traffic and may take about a minute to wake. For an always-on school site, review the current paid hosting option before purchasing. A custom domain is optional.

BEFORE SHARING PUBLICLY
- Check the school phone number and programme details.
- The text AGEB mark is a temporary logo treatment. Add your official badge image later for exact branding.
- Only publish school photos you have permission to use.
- The enquiry form opens a WhatsApp message for the visitor to review and send; it does not save their details on the website.
- Do not upload passwords, private learner records or confidential exam material.

Configured WhatsApp: +256 769 793 990
Configured location: Kira-Kito, Wakiso District, Uganda
