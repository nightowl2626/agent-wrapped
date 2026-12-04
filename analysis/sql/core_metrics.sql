-- Plain-SQL versions of the headline metrics, to run on <workspace>/analysis/unified_history.sqlite.
-- Local fields (local_date, local_hour, month, weekday) are in the timezone configured in wrapped.config.json.
-- Human prompts per platform / environment
SELECT platform, environment, count(*) AS human_prompts FROM messages WHERE role='user' GROUP BY 1,2;
-- Active days (>= 1 human prompt)
SELECT count(DISTINCT local_date) AS active_days FROM messages WHERE role='user' AND local_date IS NOT NULL;
-- Prompts by local hour
SELECT local_hour, count(*) FROM messages WHERE role='user' AND local_hour IS NOT NULL GROUP BY 1 ORDER BY 1;
-- After-midnight prompts (00:00-04:59)
SELECT count(*) FROM messages WHERE role='user' AND local_hour < 5;
-- Busiest days
SELECT local_date, count(*) n FROM messages WHERE role='user' GROUP BY 1 ORDER BY n DESC LIMIT 10;
-- Project ranking by prompts (cross-platform project key)
SELECT project_name, count(*) n, sum(platform='claude_code') claude_code, sum(platform='codex') codex
FROM messages WHERE role='user' AND project_key IS NOT NULL GROUP BY project_key ORDER BY n DESC LIMIT 20;
-- Tokens by platform (input includes cached input)
SELECT platform, sum(input_tokens), sum(cached_input_tokens), sum(cache_write_tokens), sum(output_tokens) FROM usage_events GROUP BY 1;
-- Tool error rate by platform & category
SELECT platform, tool_category, count(*), sum(status='error'), round(1.0*sum(status='error')/sum(status IS NOT NULL),3)
FROM tool_calls GROUP BY 1,2 ORDER BY 3 DESC;
-- Semantic (after semantic.py): nicknames, profanity, frustration by hour band
SELECT lower(nick), count(*) FROM enriched_messages WHERE nick IS NOT NULL GROUP BY 1 ORDER BY 2 DESC;
SELECT prof, count(*) FROM enriched_messages WHERE prof IS NOT NULL AND prof != '[]' GROUP BY 1 ORDER BY 2 DESC;
SELECT CASE WHEN local_hour<5 THEN '00-05' WHEN local_hour<12 THEN '05-12' WHEN local_hour<18 THEN '12-18' ELSE '18-24' END band,
       round(avg(frus>=2),3) frustration_rate, count(*) FROM enriched_messages WHERE enriched=1 AND local_hour IS NOT NULL GROUP BY 1;
-- Most repeated short messages
SELECT lower(trim(content)) t, count(*) n FROM messages WHERE role='user' AND length(content)<40 GROUP BY 1 ORDER BY n DESC LIMIT 15;
