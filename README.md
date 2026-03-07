## Stock Picker - A Container Project
-- WIP --
NOTE: This project was created entirely using prompts to ChatGPT
NOTE: This project is still a work in progress. Clone or use at your own risk

The algorithms are not intended to replace a "human-in-the-loop." The containers listed below are meant as a method of narrowing the search parameters for "value" stocks.

### Collector
This container gathers the prices for approximately 1200 of the stocks with highest market capitalizations from the S&P500, NASDAQ, and NYSE, creating an independent database to be stored on a local machine (sqlite3). Additionally, it runs algorithms for basic indicators such as the EMA, MACD histogram, and RSI. It compiles the hourly snapshots into larger candles such as the 4hr, 1D, 3D, 1W, and 1M.

Based on the indicators and timeframes, it scores each stock according to an algorithm that I devised.

Future features are planned.

### Discord Bot
This container executes every hour starting at 8:45 and ends at 13:45, M-F, excluding market holidays. Currently, it posts the top 10 and bottom

Future features are planned.