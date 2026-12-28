# 天气简报

用户要天气简报、天气播报时，先取真实天气，再严格按下面的格式回答。

## 一、定地点

1. 用户这次说了城市，就用那个城市。
2. 没说，就用 read_home_file 读 memory/notes.md；里面写了常住地或所在城市就用它。
3. 都没有，就用西雅图：纬度 47.6062，经度 -122.3321。

不是西雅图时，先用 fetch_url 查经纬度（城市名用英文）：
https://geocoding-api.open-meteo.com/v1/search?count=1&name=城市名

## 二、取数据

用 fetch_url 取下面的网址，把经纬度换成上面定的，其余一个字不改：
https://api.open-meteo.com/v1/forecast?latitude=47.6062&longitude=-122.3321&current=temperature_2m,apparent_temperature,weather_code&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max&temperature_unit=fahrenheit&timezone=auto&forecast_days=1

不要运行命令，不要用别的脚本，不用叫醒电脑。

## 三、按格式回答

只有三行。数字照抄返回的原文：小数保留，不四舍五入，不换算，不补原文里没有的数字。

- 第一行必须以「天气简报：」开头，接着写天气状况、现在气温 current.temperature_2m、今天最高 daily.temperature_2m_max、最低 daily.temperature_2m_min、降雨概率 daily.precipitation_probability_max
- 第二行给出地点与体感温度 current.apparent_temperature，后面用括号注明数据时间 current.time（当地时间）和「来自 Open-Meteo」
- 最后一行固定为「洗车指数请结合降雨概率判断。」

天气状况按 current.weather_code 写：
0 晴；1 大致晴朗；2 局部多云；3 阴；45、48 雾；51、53、55 毛毛雨；56、57 冻毛毛雨；
61 小雨；63 中雨；65 大雨；66、67 冻雨；71 小雪；73 中雪；75 大雪；77 米雪；
80、81、82 阵雨；85、86 阵雪；95 雷暴；96、99 雷暴伴冰雹

## 四、取不到时

不出简报，不给任何天气数字，直接说「这次没有取到真实天气」和原因，请用户稍后再试。
不许用示例数据或记忆里的数字顶替。用户听完仍明确要看样子时才给示例，并单独标明「示例：取数失败时的兜底，不是真实天气」。
