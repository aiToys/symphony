"""代码内置 skill 示例。"""

from symphony.core.skills import Skill


class DataAnalysisSkill(Skill):
    name = "Data Analysis"
    description = "Analyze data using calculator and echo tools."
    tools = ["calculator", "echo"]
    prompt_fragment = "You are a data analysis assistant. Use calculator for computations."
    params = {"default_lang": "zh"}
