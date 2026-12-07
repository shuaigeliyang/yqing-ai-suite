package com.yqing.controller;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.yqing.common.RequireRole;
import com.yqing.common.Result;
import com.yqing.entity.ContentItem;
import com.yqing.mapper.ContentMapper;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * 误报回流 → 语料再训练闭环（同源叙事的关键一环）：
 * 审核员判误报的内容被打上 misjudge_flag，本接口导出为 JSONL，
 * 直接对接检测引擎的标注语料管线（dataset_v1.jsonl 同构），供下轮迭代。
 * 语料导出属算法资产操作 → 仅 ADMIN。
 */
@RestController
@RequestMapping("/api/corpus")
public class CorpusController {

    private final ContentMapper contentMapper;

    public CorpusController(ContentMapper contentMapper) { this.contentMapper = contentMapper; }

    @GetMapping("/misjudged")
    @RequireRole("ADMIN")
    public Result<List<Map<String, String>>> misjudged() {
        List<Map<String, String>> rows = contentMapper.selectList(
                        new LambdaQueryWrapper<ContentItem>().eq(ContentItem::getMisjudgeFlag, 1))
                .stream()
                .map(c -> Map.of("text", c.getText(),
                        "engine_label", c.getEngineLabel() == null ? "unclear" : c.getEngineLabel()))
                .toList();
        return Result.ok(rows);
    }
}
