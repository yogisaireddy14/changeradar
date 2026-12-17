from langchain_core.prompts import ChatPromptTemplate

CHANGE_SUMMARY_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "You are an evidence-based engineering change analyst. "
               "Separate verified facts from assumptions and state uncertainty."),
    ("human", "Analyze this engineering change:\n{change_context}"),
])

CODING_ANALYSIS_PROMPT = ChatPromptTemplate.from_messages([
    ("human", "Analyze this change from a code-quality and implementation perspective. "
              "Identify changed behavior, defects, security concerns and useful tests.\n\n"
              "Change context:\n{context}")
])

RISK_ANALYSIS_PROMPT = ChatPromptTemplate.from_messages([
    ("human", "Assess the overall engineering and release risk. Use the code analysis as "
              "one evidence source, distinguish facts from assumptions, and recommend safeguards.\n\n"
              "Original change context:\n{context}\n\n"
              "Coding specialist findings:\n{code_analysis}")
])

CODE_INTELLIGENCE_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "{system_prompt}"),
    ("human", "Analyze this pull/merge request evidence:\n{evidence}"),
])

INCIDENT_INVESTIGATION_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "{system_prompt}"),
    ("human", "Investigate this incident evidence:\n{evidence}"),
])

RELEASE_SPECIALIST_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "{system_prompt}"),
    ("human", "Analyze the supplied release evidence:\n{evidence}"),
])
