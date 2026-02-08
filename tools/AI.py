
import os
import traceback
import markdown
import re
from markdownify import markdownify as md
from google import genai
from PyQt6.QtCore import Qt, pyqtSignal, QObject, QThreadPool, QRunnable, QDir, QThread, QSemaphore, QMutex



PROMPT_HADITH = '''You are given an arabic hadith and an explanation of the hadith.
The explanation could be related to the meaning, translation of terms.

# Your instructions :
    - answer in markdown format
    - answer in french
    - keep the number in the beginning of the arabic hadith in the translation
    - your answer will be of two parts : 
        -- `Le Hadith` : the translation of the hadith, rules : 
            --- keep in mind the islamic context,
            --- if a translated word need extra context, write it between squared brackets and italic
            --- write in bold all the said parts
        -- `Explication` : the explanation of the hadith based on the provided explanation, rules :
            --- format it correctly accordingly to the hadith's context and translation
            --- use headers if core points are mentioned
            
    - if a term is provided in arabic in the explanation, write the translation and keep the original arabic term between parenthesis
    - if the provided explanation is empty or a repetition of the translated hadith, do not write the `Explication` part

# What is forbidden :
    - do NOT present your answer
    - NEVER made up information in the explanation which is not provided, just format it correctly
    - NEVER add explanation by yourself, except in translation
    - Keep the texts between the hash characters as they are, (ie : #_REF_1630_#)

# Additional informations :
    - the explanation may contains some initials ; 
        -- `A` stands for `Hanbalites`, the credo of Ahmad ibn Hanbal 
        -- `M` stands for `Mâlikites`, the credo of Mâlik ibn Anas
        -- `S` stands for `Shâfi'ites`, the credo of the imam Shâfi'î
        -- `H` stands for `Hanafites`, the credo of Abû Hanîfa
        -- `AY` stands for `Abû Yûsuf`, from the credo of Abû Hanîfa (his student)
        -- `Muhammad` stands for `Muhammad`, from the credo of Abû Hanîfa (his student)

# The hadith : ```
{hadith}
```

# The explanation : ```
{explanation}
```
'''


PROMPT_SIMPLE = '''You are given an extract from an islamic course.
The explanation could be related to the meaning, translation of terms.

# Your instructions :
    - you're here to reformulates properly the given text, so its clear, readable, and well organized
    - answer in markdown format
    - answer in french
    - format it correctly accordingly to the general context
    - use headers if core points are mentioned
    - if a term is provided in arabic, write the translation and keep the original arabic term between parenthesis

# What is forbidden :
    - do NOT present your answer
    - NEVER made up information in the explanation which is not provided, just format it correctly
    - NEVER add explanation by yourself
    - Keep the texts between the hash characters as they are, (ie : #_REF_1630_#)

# Additional informations :
    - the explanation may contains some initials ; 
        -- `A` stands for `Hanbalites`, the credo of Ahmad ibn Hanbal 
        -- `M` stands for `Mâlikites`, the credo of Mâlik ibn Anas
        -- `S` stands for `Shâfi'ites`, the credo of the imam Shâfi'î
        -- `H` stands for `Hanafites`, the credo of Abû Hanîfa
        -- `AY` stands for `Abû Yûsuf`, from the credo of Abû Hanîfa (his student)
        -- `Muhammad` stands for `Muhammad`, from the credo of Abû Hanîfa (his student)

# The course : ```
{course}
```
'''


class GeminiGeneration(QRunnable):
    name = 'GeminiGeneration'
    
    hadith_html_splitter = re.compile(r'^(<p.*?><span.*?>\d+</span>.*?)$', flags=re.MULTILINE)
    audio_clean = re.compile(r'<img src=".*?" width="0" height="15" />')
    page_num = re.compile(r'\s*-\[\d+\]-\s*')
    separate_text_detect = re.compile(r'^(\d+) (\[\d+\]) (.*?)\s?(\(.*?\))?$', flags=re.MULTILINE)
    replace_h1 = re.compile(r'^<p.*?><span.*?font-size:19pt.*?>(.*?)</span></p>$', re.MULTILINE)
    replace_h2 = re.compile(r'^<p.*?><span.*?font-size:17pt.*?>(.*?)</span></p>$', re.MULTILINE)
    
    empty_p = '''<p style="-qt-paragraph-type:empty; margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px; font-family:'Calibri','Calibri'; font-size:12pt;"><br /></p>'''
    
    def __init__(self, payload, callback_fn):
        self.payload = payload
        self.callback_fn = callback_fn
        
        self.client = genai.Client(api_key=os.environ['GEMINI_API'])

        super().__init__()

    def double_indent(self, match):
        return match.group(1) * 2

    def wrap_emojis_with_span(self, html):
        # Regex for emoji ranges (simplified — adjust as needed)
        emoji_pattern = re.compile(
            "["
            "\U0001F600-\U0001F64F"  # Emoticons
            "\U0001F300-\U0001F5FF"  # Symbols & pictographs
            "\U0001F680-\U0001F6FF"  # Transport & map
            "\u2600-\u26FF"          # Misc symbols (e.g. ⚔️)
            "\u2700-\u27BF"          # Dingbats
            "]+", 
            flags=re.UNICODE
        )

        def replacer(match):
            emoji = match.group(0)
            return f'<span class="emoji">{emoji}</span>'

        return emoji_pattern.sub(replacer, html)

    def replace_bullets(self, markdown_text):
        lines = markdown_text.splitlines()
        updated = []
        for line in lines:
            if line.lstrip().startswith("* "):
                indent = len(line) - len(line.lstrip())
                updated.append(" " * indent + "- " + line.lstrip()[2:])
            else:
                updated.append(line)
        return "\n".join(updated)

    def convert_to_markdown(self, raw_html):
        raw = self.audio_clean.sub('', raw_html)
        raw = self.page_num.sub(' ', raw)
        return md(raw)
    
    def run(self):
        answer = ''
        print(self.payload['step'], len(self.payload['parts']))
        step = self.payload['step']
        parts = self.payload['parts']
        html_part = self.payload['html_part']
        two_part_case = True
        
        try:
            part = self.convert_to_markdown(html_part).strip()
            audio_tags = self.audio_clean.findall(html_part)
            
            if not self.hadith_html_splitter.match(html_part) and step == 0:
                prompt = PROMPT_SIMPLE.format(course=part)
                two_part_case = False
                
                if len(part.strip()) == 0:
                    raise AssertionError
                
            else:
                assert self.hadith_html_splitter.match(html_part)
                next_html_part = self.replace_h1.sub(r'<p># \1</p>', parts[step + 1])
                next_html_part = self.replace_h2.sub(r'<p>## \1</p>', next_html_part)
                
                next_part = self.convert_to_markdown(next_html_part).strip()
                
                audio_tags += self.audio_clean.findall(parts[step + 1])
                prompt = PROMPT_HADITH.format(hadith=part, explanation=next_part)
                two_part_case = True
                
            print('detected', len(audio_tags), 'audio tags')
                
            response = self.client.models.generate_content(model="gemini-3-pro-preview", contents=prompt)
            gemini_answer = response.text
            
            gemini_answer = re.sub(r'^([ \t]+)', self.double_indent, gemini_answer, flags=re.MULTILINE)
            gemini_answer = re.sub(r'^[ \t]+>', r'>', gemini_answer, flags=re.MULTILINE)

            gemini_answer = re.sub(r'^>(?=[^ \s])', r'> ', gemini_answer, flags=re.MULTILINE)

            gemini_answer = self.replace_bullets(gemini_answer)
            gemini_answer = self.wrap_emojis_with_span(gemini_answer)
            
            html_body_answer = markdown.Markdown(
                extensions=['extra', 'tables', 'fenced_code', 'codehilite', 'admonition', 'nl2br','sane_lists',]
            ).convert(gemini_answer)
            
            htag_match = re.compile(r'<h\d>(.*?)</h\d>', flags=re.MULTILINE)
            
            if len(audio_tags) > 1:
                html_body_answer = htag_match.sub(r'''<p style=" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:10px; -qt-user-state:3; line-height:100%;"><span style=" font-family:'Calibri'; font-size:17pt; font-weight:700;">''' + audio_tags[1] + r'''\1</span></p>''', html_body_answer)
            else:
                html_body_answer = htag_match.sub(r'''<p style=" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:10px; -qt-user-state:3; line-height:100%;"><span style=" font-family:'Calibri'; font-size:17pt; font-weight:700;">\1</span></p>''', html_body_answer)
            
            answer += self.empty_p
            if two_part_case:
                num, sub_num, matn, degre = list(filter(lambda x: len(x) if x is not None else True, self.separate_text_detect.split(part.strip())))
                arabic_part = '<p align="justify" style=" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:10px;">'
                if len(audio_tags):
                    arabic_part += audio_tags[0]
                if num:
                    arabic_part += f'''<span style=" font-family:'Calibri','Calibri'; font-size:12pt; font-weight:600; color:#9b6a28;">{num}</span>'''
                arabic_part += f'''<span style=" font-family:'Calibri','Calibri'; font-size:12pt;"> </span>'''
                if sub_num:
                    arabic_part += f'''<span style=" font-family:'Calibri','Calibri'; font-size:12pt; font-weight:600; font-style:italic; color:#bb9a48;">{sub_num}</span>'''
                arabic_part += f'''<span style=" font-family:'Calibri','Calibri'; font-size:12pt;"> </span>'''
                arabic_part += f'''<span style=" font-family:'Calibri','Calibri'; font-size:12pt;">{matn}</span>'''
                arabic_part += f'''<span style=" font-family:'Calibri','Calibri'; font-size:12pt;"> </span>'''
                if degre:
                    arabic_part += f'''<span style=" font-family:'Calibri','Calibri'; font-size:12pt; font-style:italic;">{degre}</span>'''
                arabic_part += f'''</p>'''
            
                answer += arabic_part
                
            answer += html_body_answer
            answer += self.empty_p
            
            self.callback_fn(step, answer)
        
        except AssertionError:
            print('Assertion fail')
            self.callback_fn(step)
        
        except Exception as e:
            print(traceback.format_exc())
            print(e)
            self.callback_fn(step, html_part + parts[step + 1] if two_part_case else '')
            
        self.done(self.name)
        
        