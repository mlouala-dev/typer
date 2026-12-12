"""
Gemini-powered text transformation helpers.

This module prepares prompts for Gemini, converts HTML to markdown, post-processes
model responses, and emits HTML back into the editor pipeline.
"""
import os
import traceback
import markdown
import re
from markdownify import markdownify as md
from google import genai
from PyQt6.QtCore import QRunnable

from tools import G
from tools.styles import Styles


def gemini_api_key() -> str:
    return os.getenv('GEMINI_API', '').strip()

# Prompt template for processing Hadith texts with explanations.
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


# Prompt template for processing general Islamic course texts.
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
    """
    Worker runnable that calls Gemini and formats the result for insertion.

    The runnable expects a payload with:
    - step: index of the current part
    - parts: list of HTML segments
    - html_part: the current HTML segment
    """
    name = 'GeminiGeneration'
    
    # Match a hadith line that starts with a numbered span in HTML.
    hadith_html_splitter = re.compile(r'^(<p.*?><span.*?>\d+</span>.*?)$', flags=re.MULTILINE)
    # Strip inline audio markers that should not be sent to the model.
    audio_clean = re.compile(r'<img src=".*?" width="0" height="15" />')
    # Remove page-number decorations in the markdown conversion.
    page_num = re.compile(r'\s*-\[\d+\]-\s*')
    # Detect "number [sub-number] text (optional degree)" layout.
    separate_text_detect = re.compile(r'^(\d+) (\[\d+\]) (.*?)\s?(\(.*?\))?$', flags=re.MULTILINE)
    # Replace H1/H2-like spans in HTML to markdown headers before conversion.
    replace_h1 = re.compile(r'^<p.*?><span.*?font-size:19pt.*?>(.*?)</span></p>$', re.MULTILINE)
    replace_h2 = re.compile(r'^<p.*?><span.*?font-size:17pt.*?>(.*?)</span></p>$', re.MULTILINE)
    
    # Empty paragraph used as a separator in Qt's rich text.
    empty_p = '''<p style="-qt-paragraph-type:empty; margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px; font-family:'Calibri','Calibri'; font-size:12pt;"><br /></p>'''
    
    def __init__(self, payload, callback_fn):
        """
        :param payload: dict with 'step', 'parts', and 'html_part'.
        :param callback_fn: function called with (step, html) when done.
        """
        self.payload = payload
        self.callback_fn = callback_fn
        self.terminate = False
        
        key = gemini_api_key()
        if not key:
            raise ValueError('Set GEMINI_API before using Gemini.')
        self.client = genai.Client(api_key=key)

        super().__init__()

    def double_indent(self, match):
        """
        Double the indentation width for a matched whitespace prefix.

        :param match: The regex match object containing the whitespace.
        :return: Doubled whitespace string.
        """
        return match.group(1) * 2

    def wrap_emojis_with_span(self, html):
        """
        Wrap emoji characters with a span so they can be styled consistently.

        :param html: Input HTML string.
        :return: HTML string with emojis wrapped in <span class="emoji">.
        """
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
        """
        Normalize markdown bullets from '*' to '-' while preserving indentation.

        :param markdown_text: Input markdown text.
        :return: Normalized markdown text.
        """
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
        """
        Convert HTML to markdown while removing audio tags and page numbers.

        :param raw_html: Input HTML string.
        :return: Cleaned markdown string.
        """
        raw = self.audio_clean.sub('', raw_html)
        raw = self.page_num.sub(' ', raw)
        return md(raw)
    
    def run(self):
        """
        Main worker routine: build prompt, call Gemini, post-process, and emit.

        This method performs the following steps:
        1. Prepares the prompt based on whether the content is a Hadith or simple text.
        2. Calls the Gemini API to generate the formatted response.
        3. Post-processes the response (indentation, bullets, emojis).
        4. Converts the result back to HTML.
        5. Reconstructs specific HTML structures (headers, audio tags, Hadith formatting).
        6. Emits the final HTML via the callback function.
        """
        answer = ''
        step = self.payload['step']
        parts = self.payload['parts']
        html_part = self.payload['html_part']
        two_part_case = True
        
        try:
            if self.terminate:
                self.done(self.name)
                return
            # Convert the current HTML part to markdown and clean up audio tags
            part = self.convert_to_markdown(html_part).strip()
            audio_tags = self.audio_clean.findall(html_part)
            
            # If the current part isn't a hadith, run the simple prompt.
            if not self.hadith_html_splitter.match(html_part) and step == 0:
                prompt = PROMPT_SIMPLE.format(course=part)
                two_part_case = False

                # Verify that we have content to process
                if len(part.strip()) == 0:
                    raise AssertionError

            else:
                # Hadith + explanation spans two consecutive parts.
                assert self.hadith_html_splitter.match(html_part)

            next_part = ''
            if step + 1 < len(parts):
                # Prepare the next part (explanation) by converting H1/H2 tags to markdown headers
                next_html_part = self.replace_h1.sub(r'<p># \1</p>', parts[step + 1])
                next_html_part = self.replace_h2.sub(r'<p>## \1</p>', next_html_part)

                next_part = self.convert_to_markdown(next_html_part).strip()

                # Collect audio tags from the explanation part as well
                audio_tags += self.audio_clean.findall(parts[step + 1])

            # Format the prompt with both the Hadith and its explanation
            prompt = PROMPT_HADITH.format(hadith=part, explanation=next_part)
            two_part_case = True
                
            # Call Gemini API
            response = self.client.models.generate_content(model="gemini-3-pro-preview", contents=prompt)
            gemini_answer = response.text

            if self.terminate:
                self.done(self.name)
                return
            
            # Normalize indentation and blockquote formatting.
            gemini_answer = re.sub(r'^([ \t]+)', self.double_indent, gemini_answer, flags=re.MULTILINE)
            gemini_answer = re.sub(r'^[ \t]+>', r'>', gemini_answer, flags=re.MULTILINE)

            gemini_answer = re.sub(r'^>(?=[^ \s])', r'> ', gemini_answer, flags=re.MULTILINE)

            # Ensure consistent bullet style and emoji styling.
            gemini_answer = self.replace_bullets(gemini_answer)
            gemini_answer = self.wrap_emojis_with_span(gemini_answer)
            
            # Convert markdown to HTML using the markdown engine.
            html_body_answer = markdown.Markdown(
                extensions=['extra', 'tables', 'fenced_code', 'codehilite', 'admonition', 'nl2br','sane_lists',]
            ).convert(gemini_answer)
            
            htag_match = re.compile(r'<h(?P<level>[1-6])(?P<attrs>[^>]*)>(?P<content>.*?)</h\1>',
                                    flags=re.MULTILINE | re.DOTALL)

            heading_states = {
                1: Styles.Header.id,
                2: Styles.Title.id,
                3: Styles.Subtitle.id,
                4: getattr(Styles, "Heading4", Styles.Subtitle).id,
            }
            audio_tag = audio_tags[1] if len(audio_tags) > 1 else ''

            def _inject_state(attrs: str, state: int | None) -> str:
                if state is None:
                    return attrs
                style_match = re.search(r'style="([^"]*)"', attrs)
                if style_match:
                    style_val = style_match.group(1)
                    if "-qt-user-state" not in style_val:
                        if style_val and not style_val.endswith(';'):
                            style_val += ';'
                        style_val += f' -qt-user-state:{state};'
                        attrs = re.sub(r'style="[^"]*"', f'style="{style_val}"', attrs)
                else:
                    attrs = f'{attrs} style="-qt-user-state:{state};"' if attrs else f' style="-qt-user-state:{state};"'
                return attrs

            def _replace_heading(match: re.Match) -> str:
                level = int(match.group('level'))
                attrs = match.group('attrs') or ''
                content = match.group('content')
                state = heading_states.get(level)
                attrs = _inject_state(attrs, state)
                return f'<h{level}{attrs}>{audio_tag}{content}</h{level}>'

            # Keep HTML headers; inject user-state + audio tag if available.
            html_body_answer = htag_match.sub(_replace_heading, html_body_answer)
            
            answer += self.empty_p
            if two_part_case:
                # Rebuild the original Arabic hadith line with styling.
                # We expect the format: Number [SubNumber] Text (Degree)
                # Fall back gracefully when the input doesn't match the expected pattern.
                num = sub_num = degre = None
                matn = part.strip()
                match = self.separate_text_detect.match(matn)
                if match:
                    num, sub_num, matn, degre = match.groups()
                arabic_part = '<p align="justify" style=" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:10px;">'
                
                # Add the first audio tag if present (usually for the Hadith arabic text)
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
            
            # Emit final HTML for insertion.
            self.callback_fn(step, answer)
        
        except AssertionError:
            self.callback_fn(step)
        
        except Exception as e:
            # Fallback: return raw HTML if model processing fails.
            G.error_exception(e, e.__traceback__)
            # If it was a two-part case, return both parts concatenated, otherwise just the current part
            fallback = html_part
            if two_part_case and step + 1 < len(parts):
                fallback += parts[step + 1]
            self.callback_fn(step, fallback)
            
        self.done(self.name)
        
        
